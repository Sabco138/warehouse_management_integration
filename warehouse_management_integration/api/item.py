# Copyright (c) 2026, Angel and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import cint, flt


@frappe.whitelist()
def get_leaf_warehouses(warehouse_group):
	"""Retrieves all leaf warehouses (is_group = 0) under the specified warehouse group."""
	if not warehouse_group:
		return []

	group_wh = frappe.db.get_value(
		"Warehouse",
		warehouse_group,
		["name", "lft", "rgt", "is_group"],
		as_dict=True,
	)

	if not group_wh:
		return []

	if group_wh.is_group:
		leaf_warehouses = frappe.get_all(
			"Warehouse",
			filters={
				"lft": (">", group_wh.lft),
				"rgt": ("<", group_wh.rgt),
				"is_group": 0,
				"disabled": 0,
			},
			pluck="name",
			order_by="name asc",
		)
		return leaf_warehouses
	else:
		return [group_wh.name]


@frappe.whitelist()
def get_storage_warehouses_query(doctype, txt, searchfield, start, page_len, filters):
	"""Standard search query for Default Storage Warehouse Link field.
	Filters results to only leaf warehouses belonging to the selected warehouse_group.
	"""
	warehouse_group = None
	if isinstance(filters, dict):
		warehouse_group = filters.get("warehouse_group")

	conditions = ["is_group = 0", "disabled = 0"]
	params = {
		"txt": f"%{txt}%",
		"start": cint(start),
		"page_len": cint(page_len) or 20,
	}

	if warehouse_group:
		group_wh = frappe.db.get_value(
			"Warehouse", warehouse_group, ["lft", "rgt"], as_dict=True
		)
		if group_wh:
			conditions.append("lft > %(lft)s AND rgt < %(rgt)s")
			params["lft"] = group_wh.lft
			params["rgt"] = group_wh.rgt
		else:
			return []

	where_clause = " AND ".join(conditions)

	return frappe.db.sql(
		f"""
		SELECT name, warehouse_name, parent_warehouse
		FROM `tabWarehouse`
		WHERE {where_clause}
		  AND (name LIKE %(txt)s OR warehouse_name LIKE %(txt)s)
		ORDER BY name ASC
		LIMIT %(start)s, %(page_len)s
	""",
		params,
	)


@frappe.whitelist()
def get_item_warehouses_query(doctype, txt, searchfield, start, page_len, filters):
	"""Search query for Target/Accepted Warehouse in Purchase Order & Stock Confirmation.
	Strictly returns storage locations configured in Item Master's Warehouse tab
	(Item Storage Location), ordered by default & priority.
	If the item has no configured locations, falls back to all active leaf warehouses of the company.
	"""
	if isinstance(filters, str):
		filters = frappe.parse_json(filters) or {}

	item_code = None
	company = None
	if isinstance(filters, dict):
		item_code = filters.get("item_code")
		company = filters.get("company")

	if item_code:
		loc_conditions = [
			"isl.parent = %(item_code)s",
			"w.is_group = 0",
			"w.disabled = 0",
		]
		loc_params = {
			"item_code": item_code,
			"txt": f"%{txt or ''}%",
			"start": cint(start),
			"page_len": cint(page_len) or 20,
		}
		if company:
			loc_conditions.append("w.company = %(company)s")
			loc_params["company"] = company

		loc_where = " AND ".join(loc_conditions)

		# Check if this item has any configured locations for this company
		has_configured = frappe.db.sql(
			f"""
			SELECT 1
			FROM `tabItem Storage Location` isl
			JOIN `tabWarehouse` w ON w.name = isl.default_storage_warehouse
			WHERE {loc_where}
			LIMIT 1
			""",
			loc_params,
		)

		if has_configured:
			return frappe.db.sql(
				f"""
				SELECT isl.default_storage_warehouse
				FROM `tabItem Storage Location` isl
				JOIN `tabWarehouse` w ON w.name = isl.default_storage_warehouse
				WHERE {loc_where}
				  AND (isl.default_storage_warehouse LIKE %(txt)s OR w.warehouse_name LIKE %(txt)s)
				ORDER BY isl.priority ASC, isl.idx ASC
				LIMIT %(start)s, %(page_len)s
				""",
				loc_params,
				as_dict=False,
			)

	# Fallback: all active leaf warehouses for this company
	conditions = ["is_group = 0", "disabled = 0"]
	params = {
		"txt": f"%{txt or ''}%",
		"start": cint(start),
		"page_len": cint(page_len) or 20,
	}
	if company:
		conditions.append("company = %(company)s")
		params["company"] = company

	where_clause = " AND ".join(conditions)
	return frappe.db.sql(
		f"""
		SELECT name
		FROM `tabWarehouse`
		WHERE {where_clause}
		  AND (name LIKE %(txt)s OR warehouse_name LIKE %(txt)s)
		ORDER BY name ASC
		LIMIT %(start)s, %(page_len)s
		""",
		params,
		as_dict=False,
	)


def _get_selling_warehouses_base_rows(item_code, company=None):
	from frappe.utils import cint, flt

	if not item_code:
		return [], False

	locations = get_item_storage_locations(item_code, company=company)
	candidate_warehouses = []
	loc_meta = {}
	for loc in locations:
		wh = loc.get("default_storage_warehouse")
		if wh and wh not in loc_meta:
			candidate_warehouses.append(wh)
			loc_meta[wh] = loc

	if not candidate_warehouses:
		return [], False

	wh_filters = {"name": ["in", candidate_warehouses], "disabled": 0, "is_group": 0}
	if company:
		wh_filters["company"] = company

	wh_rows = frappe.get_all(
		"Warehouse",
		filters=wh_filters,
		fields=["name", "warehouse_name"],
	)
	wh_map = {w.name: w for w in wh_rows}
	active_candidates = [wh for wh in candidate_warehouses if wh in wh_map]
	if not active_candidates:
		return [], False

	rows = []
	for wh in active_candidates:
		meta = loc_meta[wh]
		rows.append(
			{
				"warehouse": wh,
				"warehouse_name": wh_map[wh].warehouse_name or wh,
				"priority": cint(meta.get("priority")) or 1,
				"idx": cint(meta.get("idx")),
			}
		)
	return rows, True


@frappe.whitelist()
def get_item_selling_storage_warehouse(item_code, company=None):
	from frappe.utils import cint, flt

	if not item_code:
		return None

	is_stock_item = cint(frappe.db.get_value("Item", item_code, "is_stock_item"))
	if not is_stock_item:
		return None

	rows, has_configured = _get_selling_warehouses_base_rows(item_code, company=company)
	if has_configured and rows:
		return rows[0]["warehouse"]

	return get_item_default_storage_warehouse(item_code, company=company)


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_item_selling_warehouses_query(doctype, txt, searchfield, start, page_len, filters):
	from frappe.utils import cint, flt

	if isinstance(filters, str):
		filters = frappe.parse_json(filters) or {}
	filters = filters or {}

	item_code = filters.get("item_code")
	company = filters.get("company")
	start = cint(start)
	page_len = cint(page_len) or 20
	txt_lower = (txt or "").strip().lower()

	is_stock_item = (
		cint(frappe.db.get_value("Item", item_code, "is_stock_item")) if item_code else 0
	)

	if item_code and is_stock_item:
		rows, has_configured = _get_selling_warehouses_base_rows(item_code, company=company)
		if has_configured and rows:
			display_rows = rows
			if txt_lower:
				display_rows = [
					r
					for r in display_rows
					if txt_lower in r["warehouse"].lower()
					or txt_lower in (r["warehouse_name"] or "").lower()
				]
			page_rows = display_rows[start : start + page_len]
			return [(r["warehouse"],) for r in page_rows]

	# Fallback when item has no configured Item Master locations or is a non-stock item
	params = {
		"txt": f"%{txt or ''}%",
		"start": start,
		"page_len": page_len,
	}
	company_cond = ""
	if company:
		company_cond = "AND w.company = %(company)s"
		params["company"] = company

	return frappe.db.sql(
		f"""
		SELECT w.name
		FROM `tabWarehouse` w
		WHERE w.disabled = 0
		  AND w.is_group = 0
		  {company_cond}
		  AND (w.name LIKE %(txt)s OR w.warehouse_name LIKE %(txt)s)
		ORDER BY w.name ASC
		LIMIT %(page_len)s OFFSET %(start)s
		""",
		params,
		as_dict=False,
	)


@frappe.whitelist()
def get_item_default_storage_warehouse(item_code, company=None, warehouse_group=None):
	"""Returns the default storage warehouse (leaf bin) for the item.

	1. If warehouse_group is provided:
	   - Look for row in Item Storage Location where warehouse_group matches.
	   - If warehouse_group is a leaf warehouse, also check its parent group.
	2. If company is provided:
	   - Look for row where company matches.
	3. Fallback to the first row in Item Storage Location for this item.

	Ordering:
	- priority ASC (1 = highest priority, then 2, 3...)
	- idx ASC
	"""
	if not item_code:
		return None

	order_by = "priority asc, idx asc"

	# 1. Try matching with warehouse_group
	if warehouse_group:
		wh_data = frappe.db.get_value(
			"Warehouse", warehouse_group, ["is_group", "parent_warehouse"], as_dict=True
		)
		possible_groups = [warehouse_group]
		if wh_data and wh_data.parent_warehouse:
			possible_groups.append(wh_data.parent_warehouse)

		target = frappe.db.get_value(
			"Item Storage Location",
			{
				"parent": item_code,
				"warehouse_group": ["in", possible_groups],
			},
			"default_storage_warehouse",
			order_by=order_by,
		)
		if target:
			return target

	# 2. Try matching with company
	if company:
		target = frappe.db.get_value(
			"Item Storage Location",
			{"parent": item_code, "company": company},
			"default_storage_warehouse",
			order_by=order_by,
		)
		if target:
			return target

	# 3. Fallback to first row
	target = frappe.db.get_value(
		"Item Storage Location",
		{"parent": item_code},
		"default_storage_warehouse",
		order_by=order_by,
	)
	return target


@frappe.whitelist()
def get_item_storage_locations(item_code, company=None, warehouse_group=None):
	"""Returns all configured storage locations for an item ordered by priority."""
	if not item_code:
		return []

	order_by = "priority asc, idx asc"

	# 1. Try with company and warehouse_group filters
	filters = {"parent": item_code}
	if company:
		filters["company"] = company
	if warehouse_group:
		filters["warehouse_group"] = warehouse_group

	locations = frappe.get_all(
		"Item Storage Location",
		filters=filters,
		fields=[
			"name",
			"company",
			"warehouse_group",
			"default_storage_warehouse",
			"priority",
			"idx",
		],
		order_by=order_by,
	)

	# 2. Fallback: if company filter yielded no locations, query without company filter
	if not locations and company:
		fallback_filters = {"parent": item_code}
		if warehouse_group:
			fallback_filters["warehouse_group"] = warehouse_group
		locations = frappe.get_all(
			"Item Storage Location",
			filters=fallback_filters,
			fields=[
				"name",
				"company",
				"warehouse_group",
				"default_storage_warehouse",
				"priority",
				"idx",
			],
			order_by=order_by,
		)

	return locations


@frappe.whitelist()
def get_item_next_priority_storage_warehouse(item_code, company=None, exclude_warehouses=None):
	"""Returns the next priority storage location for an item, excluding already used warehouses."""
	if not item_code:
		return None

	if isinstance(exclude_warehouses, str):
		try:
			exclude_warehouses = frappe.parse_json(exclude_warehouses)
		except Exception:
			exclude_warehouses = [exclude_warehouses]
	if not exclude_warehouses:
		exclude_warehouses = []

	locations = get_item_storage_locations(item_code, company=company)
	# 1. Find the first location not in exclude_warehouses
	for loc in locations:
		wh = loc.default_storage_warehouse
		if wh and wh not in exclude_warehouses:
			return wh

	# 2. Fallback: if all configured locations were used, return the last or first location
	if locations:
		return locations[-1].default_storage_warehouse or locations[0].default_storage_warehouse

	return None


def validate_item_warehouses(doc, method=None):
	"""Server-side validation hook for Item doc:
	Validates each row in custom_storage_locations:
	1. Allows multiple storage locations for an item with priority assignment.
	2. Validates that warehouse_group is a group warehouse (is_group = 1).
	3. Validates that default_storage_warehouse is a leaf warehouse (is_group = 0).
	4. Validates that default_storage_warehouse is a descendant of warehouse_group.
	5. Prevents duplicate storage locations for the same warehouse group.
	6. Normalizes priority to positive integer.
	"""
	storage_locations = doc.get("custom_storage_locations", [])
	if not storage_locations:
		return

	locations_seen = set()

	for row in storage_locations:
		if not row.warehouse_group:
			continue

		# Normalize priority
		if not row.get("priority") or cint(row.get("priority")) < 1:
			row.priority = cint(row.idx) or 1
		else:
			row.priority = cint(row.priority)

		loc_key = (row.warehouse_group, row.default_storage_warehouse)
		if row.default_storage_warehouse and loc_key in locations_seen:
			frappe.throw(
				_(
					"Row {0}: Duplicate entry for Storage Warehouse <b>{1}</b> under Warehouse Group <b>{2}</b>."
				).format(row.idx, row.default_storage_warehouse, row.warehouse_group)
			)
		locations_seen.add(loc_key)

		is_group = frappe.db.get_value("Warehouse", row.warehouse_group, "is_group")
		if not is_group:
			frappe.throw(
				_(
					"Row {0}: Warehouse Group <b>{1}</b> must be a Group Warehouse (is_group = 1)."
				).format(row.idx, row.warehouse_group)
			)

		if row.default_storage_warehouse:
			is_leaf_group = frappe.db.get_value(
				"Warehouse", row.default_storage_warehouse, "is_group"
			)
			if is_leaf_group:
				frappe.throw(
					_(
						"Row {0}: Storage Warehouse <b>{1}</b> must be a Leaf Warehouse (cannot be a group)."
					).format(row.idx, row.default_storage_warehouse)
				)

			group_wh = frappe.db.get_value(
				"Warehouse", row.warehouse_group, ["lft", "rgt"], as_dict=True
			)
			leaf_wh = frappe.db.get_value(
				"Warehouse",
				row.default_storage_warehouse,
				["lft", "rgt"],
				as_dict=True,
			)

			if group_wh and leaf_wh:
				if not (leaf_wh.lft > group_wh.lft and leaf_wh.rgt < group_wh.rgt):
					frappe.throw(
						_(
							"Row {0}: Storage Warehouse <b>{1}</b> does not belong to the selected Warehouse Group <b>{2}</b>."
						).format(
							row.idx,
							row.default_storage_warehouse,
							row.warehouse_group,
						)
					)


def validate_item_components(doc, method=None):
	"""Validate custom_components when custom_has_multiple_components is enabled."""
	if not cint(doc.get("custom_has_multiple_components")):
		return

	components = doc.get("custom_components") or []
	if not components:
		frappe.throw(
			_("Please add at least one component when 'Has Multiple Components' is checked.")
		)

	seen_names = set()
	for row in components:
		name = (row.get("component_name") or "").strip()
		if not name:
			frappe.throw(_("Row {0}: Component Name is mandatory.").format(row.idx))
		row.component_name = name

		key = name.lower()
		if key in seen_names:
			frappe.throw(
				_("Row {0}: Duplicate Component Name <b>{1}</b>.").format(row.idx, name)
			)
		seen_names.add(key)

		if flt(row.get("box_qty")) < 0:
			frappe.throw(
				_("Row {0}: Box Qty cannot be negative.").format(row.idx)
			)


@frappe.whitelist()
def get_item_components(item_code):
	"""Return whether item has multiple components and its component rows."""
	if not item_code:
		return {"has_multiple_components": False, "components": []}

	has_multi = cint(
		frappe.db.get_value("Item", item_code, "custom_has_multiple_components")
	)
	if not has_multi:
		return {"has_multiple_components": False, "components": []}

	components = frappe.get_all(
		"Item Component",
		filters={"parent": item_code, "parenttype": "Item"},
		fields=["name", "component_name", "box_qty"],
		order_by="idx asc",
	)
	return {"has_multiple_components": True, "components": components}

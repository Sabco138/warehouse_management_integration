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


_CHILD_TO_PARENT_DOCTYPE = {
	"Quotation Item": "Quotation",
	"Sales Order Item": "Sales Order",
	"Sales Invoice Item": "Sales Invoice",
	"Delivery Note Item": "Delivery Note",
	"Purchase Order Item": "Purchase Order",
	"Purchase Receipt Item": "Purchase Receipt",
	"Purchase Invoice Item": "Purchase Invoice",
	"Material Request Item": "Material Request",
	"Stock Entry Detail": "Stock Entry",
	"Purchase Receipt Recheck Item": "Purchase Receipt",
}


def _resolve_parent_reference_doctype(reference_doctype):
	if not reference_doctype:
		return None
	return _CHILD_TO_PARENT_DOCTYPE.get(reference_doctype, reference_doctype)


def _get_permitted_leaf_warehouses(
	company=None, warehouse_group=None, candidate_warehouses=None, reference_doctype=None
):
	"""Returns active leaf warehouses accessible to the current user (respecting User Permissions)."""
	wh_filters = {"is_group": 0, "disabled": 0}
	if company:
		wh_filters["company"] = company

	if warehouse_group:
		grp = frappe.db.get_value(
			"Warehouse", warehouse_group, ["is_group", "lft", "rgt"], as_dict=True
		)
		if grp and grp.is_group:
			wh_filters["lft"] = (">", grp.lft)
			wh_filters["rgt"] = ("<", grp.rgt)

	if candidate_warehouses is not None:
		if not candidate_warehouses:
			return []
		wh_filters["name"] = ["in", list(candidate_warehouses)]

	resolved_ref = _resolve_parent_reference_doctype(reference_doctype)
	get_list_kwargs = {
		"filters": wh_filters,
		"fields": ["name", "warehouse_name"],
		"order_by": "name asc",
		"limit_page_length": 0,
		"ignore_permissions": bool(frappe.flags.ignore_permissions),
	}
	if resolved_ref:
		get_list_kwargs["reference_doctype"] = resolved_ref

	return frappe.get_list("Warehouse", **get_list_kwargs)


def _filter_warehouses_by_txt(rows, txt, warehouse_key="name"):
	txt_lower = (txt or "").strip().lower()
	if not txt_lower:
		return rows
	return [
		r
		for r in rows
		if txt_lower in (r.get(warehouse_key) or "").lower()
		or txt_lower in (r.get("warehouse_name") or "").lower()
	]


def _get_item_ordered_storage_rows(
	item_code, company=None, warehouse_group=None, reference_doctype=None
):
	"""Returns permitted configured Item Storage Location rows ordered by priority asc, idx asc."""
	if not item_code:
		return [], False

	group_filter = None
	if warehouse_group and frappe.db.get_value("Warehouse", warehouse_group, "is_group"):
		group_filter = warehouse_group

	locations = get_item_storage_locations(item_code, company=company, warehouse_group=group_filter)
	candidate_warehouses = []
	loc_meta = {}
	for loc in locations:
		wh = loc.get("default_storage_warehouse")
		if wh and wh not in loc_meta:
			candidate_warehouses.append(wh)
			loc_meta[wh] = loc

	if not candidate_warehouses:
		return [], False

	wh_rows = _get_permitted_leaf_warehouses(
		company=company,
		warehouse_group=group_filter,
		candidate_warehouses=candidate_warehouses,
		reference_doctype=reference_doctype,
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
def get_item_warehouses_query(
	doctype, txt, searchfield, start, page_len, filters, reference_doctype=None, **kwargs
):
	"""Search query for Target/Accepted Warehouse in Purchase Order, Purchase Receipt & Stock Confirmation.
	Strictly returns storage locations configured in Item Master's Warehouse tab
	(Item Storage Location) that the user has permission to access, ordered by priority.
	If the item has no permitted configured locations, falls back to permitted active leaf warehouses.
	"""
	if isinstance(filters, str):
		filters = frappe.parse_json(filters) or {}

	item_code = None
	company = None
	set_warehouse = None
	filter_doctype = None
	if isinstance(filters, dict):
		item_code = filters.get("item_code")
		company = filters.get("company")
		set_warehouse = filters.get("set_warehouse") or filters.get("warehouse_group")
		filter_doctype = filters.get("doctype")

	ref_doctype = _resolve_parent_reference_doctype(filter_doctype or reference_doctype)
	start = cint(start)
	page_len = cint(page_len) or 20
	group_filter = (
		set_warehouse
		if set_warehouse and frappe.db.get_value("Warehouse", set_warehouse, "is_group")
		else None
	)

	if item_code:
		rows, has_configured = _get_item_ordered_storage_rows(
			item_code,
			company=company,
			warehouse_group=group_filter,
			reference_doctype=ref_doctype,
		)
		if has_configured and rows:
			filtered = _filter_warehouses_by_txt(rows, txt, warehouse_key="warehouse")
			page_rows = filtered[start : start + page_len]
			return [(r["warehouse"],) for r in page_rows]

	# Fallback: all active leaf warehouses permitted for this user and company
	fallback_rows = _get_permitted_leaf_warehouses(
		company=company, warehouse_group=group_filter, reference_doctype=ref_doctype
	)
	filtered_fallback = _filter_warehouses_by_txt(fallback_rows, txt, warehouse_key="name")
	page_rows = filtered_fallback[start : start + page_len]
	return [(r["name"],) for r in page_rows]


def _get_selling_warehouses_base_rows(
	item_code, company=None, warehouse_group=None, reference_doctype=None
):
	return _get_item_ordered_storage_rows(
		item_code,
		company=company,
		warehouse_group=warehouse_group,
		reference_doctype=reference_doctype,
	)


@frappe.whitelist()
def get_item_selling_storage_warehouse(
	item_code, company=None, set_warehouse=None, reference_doctype=None
):
	if not item_code:
		return None

	is_stock_item = cint(frappe.db.get_value("Item", item_code, "is_stock_item"))
	if not is_stock_item:
		return None

	ref_doctype = _resolve_parent_reference_doctype(reference_doctype)
	group_filter = (
		set_warehouse
		if set_warehouse and frappe.db.get_value("Warehouse", set_warehouse, "is_group")
		else None
	)

	if set_warehouse and not group_filter:
		permitted_leaf = _get_permitted_leaf_warehouses(
			company=company,
			candidate_warehouses=[set_warehouse],
			reference_doctype=ref_doctype,
		)
		if permitted_leaf:
			return permitted_leaf[0]["name"]

	rows, has_configured = _get_selling_warehouses_base_rows(
		item_code,
		company=company,
		warehouse_group=group_filter,
		reference_doctype=ref_doctype,
	)
	if has_configured and rows:
		return rows[0]["warehouse"]

	return get_item_default_storage_warehouse(
		item_code,
		company=company,
		set_warehouse=set_warehouse,
		reference_doctype=ref_doctype,
	)


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_item_selling_warehouses_query(
	doctype, txt, searchfield, start, page_len, filters, reference_doctype=None, **kwargs
):
	if isinstance(filters, str):
		filters = frappe.parse_json(filters) or {}
	filters = filters or {}

	item_code = filters.get("item_code")
	company = filters.get("company")
	set_warehouse = filters.get("set_warehouse") or filters.get("warehouse_group")
	ref_doctype = _resolve_parent_reference_doctype(filters.get("doctype") or reference_doctype)
	start = cint(start)
	page_len = cint(page_len) or 20

	group_filter = (
		set_warehouse
		if set_warehouse and frappe.db.get_value("Warehouse", set_warehouse, "is_group")
		else None
	)

	is_stock_item = (
		cint(frappe.db.get_value("Item", item_code, "is_stock_item")) if item_code else 0
	)

	if item_code and is_stock_item:
		rows, has_configured = _get_selling_warehouses_base_rows(
			item_code,
			company=company,
			warehouse_group=group_filter,
			reference_doctype=ref_doctype,
		)
		if has_configured and rows:
			filtered = _filter_warehouses_by_txt(rows, txt, warehouse_key="warehouse")
			page_rows = filtered[start : start + page_len]
			return [(r["warehouse"],) for r in page_rows]

	# Fallback when item has no permitted configured locations or is a non-stock item
	fallback_rows = _get_permitted_leaf_warehouses(
		company=company, warehouse_group=group_filter, reference_doctype=ref_doctype
	)
	filtered_fallback = _filter_warehouses_by_txt(fallback_rows, txt, warehouse_key="name")
	page_rows = filtered_fallback[start : start + page_len]
	return [(r["name"],) for r in page_rows]


@frappe.whitelist()
def get_item_default_storage_warehouse(
	item_code, company=None, warehouse_group=None, set_warehouse=None, reference_doctype=None
):
	"""Returns the default storage warehouse (leaf bin) for the item permitted to the current user.

	1. If warehouse_group (or a group set_warehouse) is provided:
	   - Look for permitted row in Item Storage Location where warehouse_group matches.
	   - If warehouse_group is a leaf warehouse, also check its parent group.
	2. If company is provided:
	   - Look for permitted row where company matches.
	3. Fallback to the first permitted row in Item Storage Location for this item.

	Ordering:
	- priority ASC (1 = highest priority, then 2, 3...)
	- idx ASC
	"""
	if not item_code:
		return None

	if not warehouse_group and set_warehouse:
		if frappe.db.get_value("Warehouse", set_warehouse, "is_group"):
			warehouse_group = set_warehouse

	ref_doctype = _resolve_parent_reference_doctype(reference_doctype)
	permitted_set = {
		w["name"]
		for w in _get_permitted_leaf_warehouses(company=company, reference_doctype=ref_doctype)
	}
	if not permitted_set:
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

		targets = frappe.get_all(
			"Item Storage Location",
			filters={
				"parent": item_code,
				"warehouse_group": ["in", possible_groups],
			},
			pluck="default_storage_warehouse",
			order_by=order_by,
		)
		for target in targets:
			if target and target in permitted_set:
				return target

	# 2. Try matching with company
	if company:
		targets = frappe.get_all(
			"Item Storage Location",
			filters={"parent": item_code, "company": company},
			pluck="default_storage_warehouse",
			order_by=order_by,
		)
		for target in targets:
			if target and target in permitted_set:
				return target

	# 3. Fallback to first permitted row
	targets = frappe.get_all(
		"Item Storage Location",
		filters={"parent": item_code},
		pluck="default_storage_warehouse",
		order_by=order_by,
	)
	for target in targets:
		if target and target in permitted_set:
			return target

	return None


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

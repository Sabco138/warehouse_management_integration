import frappe
from frappe.utils import cint

from warehouse_management_integration.api.item import (
	_get_selling_warehouses_base_rows,
	get_item_selling_storage_warehouse,
)


def set_selling_storage_locations(doc, method=None):
	"""Auto-assign first-priority Item Master storage warehouse on Quotation, Sales Order, and Sales Invoice."""
	if doc.flags.get("from_internal_material_transfer") or doc.docstatus != 0 or not doc.get("items"):
		return

	is_new_doc = doc.is_new()
	header_wh = doc.get("set_warehouse")
	has_header_wh = bool(header_wh)
	group_filter = (
		header_wh
		if header_wh and frappe.db.get_value("Warehouse", header_wh, "is_group")
		else None
	)

	item_codes = {row.item_code for row in doc.items if row.get("item_code")}
	if not item_codes:
		return

	stock_items = set(
		frappe.get_all(
			"Item",
			filters={"name": ["in", list(item_codes)], "is_stock_item": 1},
			pluck="name",
		)
	)
	if not stock_items:
		return

	warehouses = {row.warehouse for row in doc.items if row.get("warehouse")}
	group_warehouses = set()
	if warehouses:
		group_warehouses = set(
			frappe.get_all(
				"Warehouse",
				filters={"name": ["in", list(warehouses)], "is_group": 1},
				pluck="name",
			)
		)

	wh_cache = {}
	for row in doc.items:
		item_code = row.get("item_code")
		if not item_code or item_code not in stock_items:
			continue

		if item_code not in wh_cache:
			rows, has_configured = _get_selling_warehouses_base_rows(
				item_code,
				company=doc.get("company"),
				warehouse_group=group_filter,
				reference_doctype=doc.doctype,
			)
			configured_set = {r["warehouse"] for r in rows} if has_configured else set()
			default_wh = (
				rows[0]["warehouse"]
				if has_configured and rows
				else get_item_selling_storage_warehouse(
					item_code,
					company=doc.get("company"),
					set_warehouse=header_wh,
					reference_doctype=doc.doctype,
				)
			)
			wh_cache[item_code] = (default_wh, configured_set)

		target_wh, configured_set = wh_cache[item_code]
		if not target_wh:
			continue

		current_wh = row.get("warehouse")
		is_mapped_row = bool(
			row.get("sales_order") or row.get("delivery_note") or row.get("prevdoc_docname")
		)
		needs_default = not current_wh or current_wh in group_warehouses
		should_override_unconfigured = (
			not has_header_wh
			and (is_new_doc or cint(row.get("__islocal")) or row.is_new())
			and not is_mapped_row
			and bool(configured_set)
			and current_wh not in configured_set
		)

		if needs_default or should_override_unconfigured:
			row.warehouse = target_wh

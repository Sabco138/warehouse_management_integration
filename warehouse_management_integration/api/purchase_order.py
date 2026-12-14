# Copyright (c) 2026, Angel and contributors
# For license information, please see license.txt

import frappe
from warehouse_management_integration.api.item import (
	get_item_default_storage_warehouse,
)


def set_purchase_order_storage_locations(doc, method=None):
	"""Sets target warehouse for items in Purchase Order based on Item Master
	storage locations (Item Storage Location) using highest priority / default bin.

	Also overrides the warehouse copied from Sales Order when converting a
	Sales Order into a Purchase Order.
	"""
	if not doc.get("items"):
		return

	overrode_from_sales_order = False

	for row in doc.items:
		if not row.item_code:
			continue

		target_storage_wh = get_item_default_storage_warehouse(
			item_code=row.item_code,
			company=doc.company,
		)

		if not target_storage_wh:
			continue

		is_from_sales_order = bool(row.get("sales_order") or row.get("sales_order_item"))
		is_new_entry = bool(doc.is_new() or row.is_new())
		is_empty_or_group = (not row.warehouse) or bool(
			frappe.db.get_value("Warehouse", row.warehouse, "is_group")
		)

		# Override if target warehouse is empty/group OR newly mapped from Sales Order
		if is_empty_or_group or (is_from_sales_order and is_new_entry):
			row.warehouse = target_storage_wh
			if is_from_sales_order and is_new_entry:
				overrode_from_sales_order = True

	# Clear header set_warehouse copied from Sales Order so it does not conflict with per-item bins
	if overrode_from_sales_order and doc.get("set_warehouse"):
		doc.set_warehouse = None

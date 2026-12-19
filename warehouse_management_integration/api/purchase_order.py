# Copyright (c) 2026, Angel and contributors
# For license information, please see license.txt

import frappe
from warehouse_management_integration.api.item import (
	get_item_default_storage_warehouse,
)


def _assign_default_storage_locations(doc, override_from_sales_order=False):
	"""Populate empty/group item warehouses from Item Master storage locations."""
	if not doc.get("items"):
		return

	overrode_from_sales_order = False

	for row in doc.items:
		if not row.item_code:
			continue

		target_storage_wh = get_item_default_storage_warehouse(
			item_code=row.item_code,
			company=doc.company,
			set_warehouse=doc.get("set_warehouse"),
			reference_doctype=doc.doctype,
		)

		if not target_storage_wh:
			continue

		is_from_sales_order = override_from_sales_order and bool(
			row.get("sales_order") or row.get("sales_order_item")
		)
		is_new_entry = bool(doc.is_new() or row.is_new())
		is_empty_or_group = (not row.warehouse) or bool(
			frappe.db.get_value("Warehouse", row.warehouse, "is_group")
		)

		if is_empty_or_group or (is_from_sales_order and is_new_entry):
			row.warehouse = target_storage_wh
			if is_from_sales_order and is_new_entry:
				overrode_from_sales_order = True

	# Clear header set_warehouse copied from Sales Order so it does not conflict with per-item bins
	if overrode_from_sales_order and doc.get("set_warehouse"):
		doc.set_warehouse = None


def set_purchase_order_storage_locations(doc, method=None):
	"""Sets target warehouse for items in Purchase Order based on Item Master
	storage locations (Item Storage Location) using highest priority / default bin.

	Also overrides the warehouse copied from Sales Order when converting a
	Sales Order into a Purchase Order.
	"""
	_assign_default_storage_locations(doc, override_from_sales_order=True)


def set_purchase_receipt_storage_locations(doc, method=None):
	"""Sets empty/group Accepted Warehouse on Purchase Receipt items from Item Master."""
	_assign_default_storage_locations(doc, override_from_sales_order=False)


def set_material_request_storage_locations(doc, method=None):
	"""Sets empty/group Warehouse on Material Request items from Item Master."""
	_assign_default_storage_locations(doc, override_from_sales_order=False)

# Copyright (c) 2026, Angel and contributors
# For license information, please see license.txt

import frappe
from frappe import _


def setup_custom_fields():
	"""Creates or updates custom fields required for warehouse_management_integration."""
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	# Remove legacy custom_recheck_html field if it exists
	if frappe.db.exists("Custom Field", "Purchase Receipt-custom_recheck_html"):
		try:
			frappe.delete_doc("Custom Field", "Purchase Receipt-custom_recheck_html", ignore_permissions=True)
			frappe.db.commit()
		except Exception:
			pass

	custom_fields = {
		"Item": [
			{
				"fieldname": "custom_warehouse_tab",
				"label": "Warehouse",
				"fieldtype": "Tab Break",
				"insert_after": "serial_no_series",
			},
			{
				"fieldname": "custom_storage_locations_section",
				"label": "Storage Locations",
				"fieldtype": "Section Break",
				"insert_after": "custom_warehouse_tab",
			},
			{
				"fieldname": "custom_storage_locations",
				"fieldtype": "Table",
				"options": "Item Storage Location",
				"insert_after": "custom_storage_locations_section",
			},
		],
		"Purchase Receipt": [
			{
				"fieldname": "custom_recheck_tab",
				"label": "Recheck Items",
				"fieldtype": "Tab Break",
				"insert_after": "supplied_items",
			},
			{
				"fieldname": "custom_recheck_section",
				"label": "Recheck & Delivery Discrepancies",
				"fieldtype": "Section Break",
				"insert_after": "custom_recheck_tab",
			},
			{
				"fieldname": "custom_recheck_items",
				"label": "Items for Recheck",
				"fieldtype": "Table",
				"options": "Purchase Receipt Recheck Item",
				"insert_after": "custom_recheck_section",
			},
		],
		"Purchase Receipt Item": [
			{
				"fieldname": "custom_recheck",
				"label": "Needs Recheck",
				"fieldtype": "Check",
				"default": "0",
				"insert_after": "warehouse",
			},
			{
				"fieldname": "custom_recheck_status",
				"label": "Recheck Status",
				"fieldtype": "Select",
				"options": "Pending\nNeeds Recheck\nNot in Delivery\nConfirmed",
				"default": "Pending",
				"insert_after": "custom_recheck",
			},
			{
				"fieldname": "custom_recheck_reason",
				"label": "Recheck Reason",
				"fieldtype": "Select",
				"options": "\nNot in Shipment (Coming Later)\nQuantity Discrepancy\nQuality / Damaged\nWrong Location Bin\nOther",
				"insert_after": "custom_recheck_status",
			},
		],
		"UOM Conversion Detail": [
			{
				"fieldname": "custom_print_label",
				"label": "Print Label",
				"fieldtype": "Check",
				"default": "0",
				"in_list_view": 1,
				"columns": 1,
				"insert_after": "conversion_factor",
			},
		],
	}

	create_custom_fields(custom_fields, ignore_validate=True, update=True)


def ensure_custom_fields(doc=None, method=None):
	"""Hook to ensure custom fields exist in the database."""
	try:
		if not frappe.db.exists("Custom Field", "Item-custom_storage_locations"):
			setup_custom_fields()
		elif not frappe.db.exists("Custom Field", "Purchase Receipt-custom_recheck_items"):
			setup_custom_fields()
		elif not frappe.db.exists("Custom Field", "UOM Conversion Detail-custom_print_label"):
			setup_custom_fields()
	except Exception:
		pass

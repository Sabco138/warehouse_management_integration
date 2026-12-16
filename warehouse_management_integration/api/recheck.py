# Copyright (c) 2026, Angel and contributors
# For license information, please see license.txt

import json
import frappe
from frappe import _
from frappe.utils import flt, cint


def _sync_recheck_rows_on_doc(pr):
	"""Synchronizes custom_recheck_items on the given Purchase Receipt document in memory."""
	if not pr.get("items"):
		return

	# Fetch linked Stock Confirmation details if any
	sc_items = {}
	sc_name = frappe.db.get_value(
		"Stock Confirmation",
		{"purchase_receipt": pr.name, "docstatus": ["in", [0, 1]]},
		"name",
		order_by="creation desc",
	)
	if sc_name:
		sc_doc = frappe.get_doc("Stock Confirmation", sc_name)
		for row in sc_doc.items:
			key = row.purchase_receipt_item or row.item_code
			sc_items[key] = {
				"received_qty": flt(row.received_qty),
				"accepted_warehouse": row.accepted_warehouse,
				"target_warehouse": row.target_warehouse,
				"scanned_bin": row.get("scanned_bin"),
				"item_scanned": cint(row.item_scanned),
				"location_scanned": cint(row.location_scanned),
			}

	# Preserve any manually edited recheck_reason from custom_recheck_items onto pr.items
	existing_recheck = {}
	for r in pr.get("custom_recheck_items", []):
		k = r.purchase_receipt_item or r.item_code
		existing_recheck[k] = r

	pr_item_keys = set()
	for itm in pr.items:
		if itm.name:
			pr_item_keys.add(itm.name)

		existing_row = existing_recheck.get(itm.name) or existing_recheck.get(itm.item_code)
		if existing_row and existing_row.get("recheck_reason") and not itm.get("custom_recheck_reason"):
			itm.custom_recheck_reason = existing_row.recheck_reason

		sc = sc_items.get(itm.name) or sc_items.get(itm.item_code) or {}
		sc_qty = sc.get("received_qty", 0)
		sc_bin = sc.get("scanned_bin") or sc.get("accepted_warehouse") or itm.warehouse

		if existing_row:
			existing_row.purchase_receipt_item = itm.name
			existing_row.item_code = itm.item_code
			existing_row.item_name = itm.item_name
			existing_row.qty = flt(itm.qty)
			existing_row.confirmed_qty = flt(sc_qty)
			existing_row.warehouse = sc_bin
			if itm.get("custom_recheck_reason"):
				existing_row.recheck_reason = itm.custom_recheck_reason
		else:
			pr.append("custom_recheck_items", {
				"purchase_receipt_item": itm.name,
				"item_code": itm.item_code,
				"item_name": itm.item_name,
				"qty": flt(itm.qty),
				"confirmed_qty": flt(sc_qty),
				"warehouse": sc_bin,
				"recheck_reason": itm.get("custom_recheck_reason") or "",
			})

	# Remove any recheck rows for items that no longer exist in pr.items
	if pr.get("custom_recheck_items"):
		valid_rows = [
			r for r in pr.custom_recheck_items
			if (r.purchase_receipt_item and r.purchase_receipt_item in pr_item_keys)
			or any(i.item_code == r.item_code for i in pr.items)
		]
		pr.set("custom_recheck_items", valid_rows)


@frappe.whitelist()
def sync_pr_recheck_items(purchase_receipt):
	"""Populates or updates the standard child table custom_recheck_items on Purchase Receipt."""
	if not purchase_receipt:
		return {"success": False, "message": "Purchase Receipt is required."}

	pr = frappe.get_doc("Purchase Receipt", purchase_receipt)
	_sync_recheck_rows_on_doc(pr)

	if pr.docstatus == 0:
		pr.flags.ignore_permissions = True
		pr.flags.ignore_validate = True
		pr.save()

	return {"success": True, "count": len(pr.get("custom_recheck_items", []))}


def sync_pr_recheck_items_on_save(doc, method=None):
	"""Hook on Purchase Receipt validate to populate and sync custom_recheck_items during Save."""
	if doc.docstatus != 0 or not doc.get("items"):
		return

	_sync_recheck_rows_on_doc(doc)


@frappe.whitelist()
def mark_selected_for_recheck(purchase_receipt, items_data):
	"""Marks given items as Needs Recheck in both PR Item and Recheck Item child tables."""
	if not purchase_receipt:
		frappe.throw(_("Purchase Receipt is required."))

	if isinstance(items_data, str):
		items_data = json.loads(items_data)

	pr = frappe.get_doc("Purchase Receipt", purchase_receipt)
	if pr.docstatus != 0:
		frappe.throw(_("Only Draft Purchase Receipts can be modified."))

	updated_count = 0
	target_keys = set()
	reason_map = {}
	for d in items_data:
		k = d.get("purchase_receipt_item") or d.get("item_code") or d.get("name")
		if k:
			target_keys.add(k)
			reason_map[k] = d.get("recheck_reason") or "Quantity Discrepancy"

	# Update pr.items
	for itm in pr.items:
		if itm.name in target_keys or itm.item_code in target_keys:
			itm.custom_recheck = 1
			itm.custom_recheck_status = "Needs Recheck"
			itm.custom_recheck_reason = reason_map.get(itm.name) or reason_map.get(itm.item_code) or "Quantity Discrepancy"
			updated_count += 1

	# Update pr.custom_recheck_items
	for r in pr.get("custom_recheck_items", []):
		if r.purchase_receipt_item in target_keys or r.item_code in target_keys or r.name in target_keys:
			r.recheck_reason = reason_map.get(r.purchase_receipt_item) or reason_map.get(r.item_code) or reason_map.get(r.name) or "Quantity Discrepancy"

	# Also reset verification in linked Draft Stock Confirmation so worker must re-verify
	draft_sc = frappe.db.get_value(
		"Stock Confirmation",
		{"purchase_receipt": purchase_receipt, "docstatus": 0},
		"name",
	)
	if draft_sc:
		sc_doc = frappe.get_doc("Stock Confirmation", draft_sc)
		sc_updated = False
		for sc_row in sc_doc.items:
			if sc_row.purchase_receipt_item in target_keys or sc_row.item_code in target_keys:
				sc_row.item_scanned = 0
				sc_row.location_scanned = 0
				sc_row.verification_status = "Pending"
				sc_updated = True
		if sc_updated:
			sc_doc.flags.ignore_permissions = True
			sc_doc.save()

	if updated_count:
		pr.flags.ignore_permissions = True
		pr.save()

	return {"success": True, "updated_count": updated_count}


@frappe.whitelist()
def exclude_items_from_pr(purchase_receipt, item_names):
	"""Removes selected items from the Draft Purchase Receipt so they stay pending on the PO."""
	if not purchase_receipt:
		frappe.throw(_("Purchase Receipt is required."))

	if isinstance(item_names, str):
		item_names = json.loads(item_names)

	if not item_names:
		frappe.throw(_("No items selected to exclude."))

	pr = frappe.get_doc("Purchase Receipt", purchase_receipt)
	if pr.docstatus != 0:
		frappe.throw(_("Only Draft Purchase Receipts can be modified."))

	name_set = set(item_names)

	original_count = len(pr.items)
	remaining_items = [
		row
		for row in pr.items
		if row.name not in name_set and row.item_code not in name_set
	]

	if not remaining_items:
		frappe.throw(
			_("Cannot exclude all items from the Purchase Receipt. At least one item must remain.")
		)

	pr.items = remaining_items

	# Also remove from custom_recheck_items
	if pr.get("custom_recheck_items"):
		pr.custom_recheck_items = [
			r for r in pr.custom_recheck_items
			if r.name not in name_set and r.purchase_receipt_item not in name_set and r.item_code not in name_set
		]

	pr.flags.ignore_permissions = True
	pr.save()

	# Also remove from any Draft Stock Confirmation
	draft_sc = frappe.db.get_value(
		"Stock Confirmation",
		{"purchase_receipt": purchase_receipt, "docstatus": 0},
		"name",
	)
	if draft_sc:
		sc_doc = frappe.get_doc("Stock Confirmation", draft_sc)
		sc_doc.items = [
			r
			for r in sc_doc.items
			if r.purchase_receipt_item not in name_set and r.item_code not in name_set
		]
		sc_doc.flags.ignore_permissions = True
		sc_doc.save()

	excluded_count = original_count - len(remaining_items)
	return {
		"success": True,
		"excluded_count": excluded_count,
		"message": _(
			"Excluded {0} item(s) from Purchase Receipt {1}. They remain pending on the Purchase Order for the next delivery."
		).format(excluded_count, purchase_receipt),
	}


@frappe.whitelist()
def mark_item_not_in_delivery(purchase_receipt, item_code):
	"""Called from Mobile Putaway Scan when a worker marks an item as not arrived."""
	if not purchase_receipt or not item_code:
		return {"success": False}

	pr = frappe.get_doc("Purchase Receipt", purchase_receipt)
	if pr.docstatus != 0:
		return {"success": False, "message": "PR is not in Draft mode."}

	updated = False
	for row in pr.items:
		if row.item_code == item_code:
			row.custom_recheck = 1
			row.custom_recheck_status = "Not in Delivery"
			row.custom_recheck_reason = "Not in Shipment (Coming Later)"
			updated = True

	for r in pr.get("custom_recheck_items", []):
		if r.item_code == item_code:
			r.recheck_reason = "Not in Shipment (Coming Later)"
			updated = True

	if updated:
		frappe.db.sql("""
			UPDATE `tabPurchase Receipt Item`
			SET custom_recheck = 1, custom_recheck_status = 'Not in Delivery', custom_recheck_reason = 'Not in Shipment (Coming Later)'
			WHERE parent = %s AND item_code = %s
		""", (purchase_receipt, item_code))
		frappe.db.commit()

		pr.flags.ignore_permissions = True
		pr.flags.ignore_validate = True
		pr.save()

		draft_sc = frappe.db.get_value(
			"Stock Confirmation",
			{"purchase_receipt": purchase_receipt, "docstatus": 0},
			"name",
		)
		if draft_sc:
			sc_doc = frappe.get_doc("Stock Confirmation", draft_sc)
			sc_doc.items = [r for r in sc_doc.items if r.item_code != item_code]
			sc_doc.flags.ignore_permissions = True
			sc_doc.flags.ignore_validate = True
			sc_doc.save()

	return {"success": True}

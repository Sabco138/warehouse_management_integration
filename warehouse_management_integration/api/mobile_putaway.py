# Copyright (c) 2026, Angel and contributors
# For license information, please see license.txt

import json
import frappe
from frappe import _
from frappe.utils import flt, cint, nowdate, nowtime
from warehouse_management_integration.warehouse_management_integration.doctype.stock_confirmation.stock_confirmation import (
	get_items_from_purchase_receipt,
	resolve_scanned_barcode,
)
from warehouse_management_integration.api.item import (
	get_item_storage_locations,
	get_item_next_priority_storage_warehouse,
	get_item_default_storage_warehouse,
)


@frappe.whitelist()
def get_pending_receipts():
	"""Returns list of Draft Purchase Receipts for mobile put-away selection."""
	prs = frappe.db.sql(
		"""
		SELECT 
			pr.name, 
			pr.supplier, 
			pr.posting_date, 
			pr.company,
			(SELECT COUNT(*) FROM `tabPurchase Receipt Item` WHERE parent = pr.name) as total_items,
			(SELECT name FROM `tabStock Confirmation` WHERE purchase_receipt = pr.name AND docstatus = 1 LIMIT 1) as confirmed_sc,
			(SELECT name FROM `tabStock Confirmation` WHERE purchase_receipt = pr.name AND docstatus = 0 LIMIT 1) as draft_sc,
			(SELECT COUNT(*) FROM `tabPurchase Receipt Item` WHERE parent = pr.name AND custom_recheck = 1) as recheck_items
		FROM `tabPurchase Receipt` pr
		WHERE pr.docstatus = 0
		  AND pr.is_return = 0
		ORDER BY pr.creation DESC
		LIMIT 50
		""",
		as_dict=True,
	)
	return prs


@frappe.whitelist()
def get_receipt_details(receipt_name):
	"""Fetches items for a Purchase Receipt to load into the mobile put-away app.
	Preserves previously selected bins and verification statuses for all non-recheck items."""
	if not receipt_name:
		frappe.throw(_("Receipt name is required."))

	pr = frappe.get_doc("Purchase Receipt", receipt_name)
	if pr.docstatus == 2:
		frappe.throw(_("Purchase Receipt {0} is Cancelled.").format(receipt_name))

	# Check Stock Confirmation status
	confirmed_sc = frappe.db.get_value(
		"Stock Confirmation",
		{"purchase_receipt": receipt_name, "docstatus": 1},
		"name",
		order_by="creation desc",
	)
	draft_sc = frappe.db.get_value(
		"Stock Confirmation",
		{"purchase_receipt": receipt_name, "docstatus": 0},
		"name",
		order_by="creation desc",
	)
	latest_sc_name = draft_sc or confirmed_sc

	pr_recheck_info = {}
	for row in pr.items:
		pr_recheck_info[row.name] = {
			"custom_recheck": cint(row.get("custom_recheck")),
			"custom_recheck_status": row.get("custom_recheck_status") or "Pending",
			"custom_recheck_reason": row.get("custom_recheck_reason") or "",
		}

	items_data = []
	if latest_sc_name:
		sc_doc = frappe.get_doc("Stock Confirmation", latest_sc_name)
		if sc_doc.docstatus == 0:
			for row in sc_doc.items:
				rec_info = pr_recheck_info.get(row.purchase_receipt_item) or {}
				is_recheck = bool(rec_info.get("custom_recheck")) or (rec_info.get("custom_recheck_status") == "Needs Recheck")
				target_wh = row.accepted_warehouse or row.target_warehouse

				if is_recheck:
					item_scanned = 0
					location_scanned = 0
					ver_status = "Pending"
				else:
					item_scanned = cint(row.item_scanned)
					location_scanned = cint(row.location_scanned)
					ver_status = row.verification_status or ("Putaway Verified" if item_scanned and location_scanned else "Pending")

				items_data.append({
					"purchase_receipt_item": row.purchase_receipt_item,
					"item_code": row.item_code,
					"item_name": row.item_name,
					"received_qty": flt(row.received_qty),
					"pr_received_qty": flt(row.pr_received_qty) or flt(row.received_qty),
					"accepted_warehouse": target_wh,
					"target_warehouse": target_wh,
					"uom": row.uom,
					"item_scanned": item_scanned,
					"location_scanned": location_scanned,
					"verification_status": ver_status,
					"custom_recheck": 1 if is_recheck else 0,
					"custom_recheck_status": rec_info.get("custom_recheck_status", "Pending"),
					"custom_recheck_reason": rec_info.get("custom_recheck_reason", ""),
				})
		else:
			# Submitted SC: match current PR items 1-to-1 so split rows keep their own row identity and status
			from warehouse_management_integration.api.recheck import (
				build_sc_lookup_queues,
				pop_matching_sc_row,
			)

			sc_by_pr_item, sc_fallback_by_item = build_sc_lookup_queues(sc_doc.items)
			for pr_item in pr.items:
				qty = flt(pr_item.qty) or flt(pr_item.received_qty)
				if qty <= 0:
					continue

				matched_sc = pop_matching_sc_row(pr_item, sc_by_pr_item, sc_fallback_by_item)
				rec_info = pr_recheck_info.get(pr_item.name) or {}
				is_recheck = bool(rec_info.get("custom_recheck")) or (rec_info.get("custom_recheck_status") == "Needs Recheck")

				if is_recheck:
					target_wh = pr_item.warehouse or (
						matched_sc.accepted_warehouse or matched_sc.target_warehouse if matched_sc else None
					) or get_item_default_storage_warehouse(pr_item.item_code, company=pr.company)
					item_scanned = 0
					location_scanned = 0
					ver_status = "Pending"
				elif matched_sc:
					target_wh = matched_sc.accepted_warehouse or matched_sc.target_warehouse or pr_item.warehouse
					item_scanned = 1
					location_scanned = 1
					ver_status = "Putaway Verified"
				else:
					target_wh = pr_item.warehouse or get_item_default_storage_warehouse(
						pr_item.item_code, company=pr.company
					)
					item_scanned = 0
					location_scanned = 0
					ver_status = "Pending"

				items_data.append({
					"purchase_receipt_item": pr_item.name,
					"item_code": pr_item.item_code,
					"item_name": pr_item.item_name,
					"received_qty": qty,
					"pr_received_qty": qty,
					"accepted_warehouse": target_wh,
					"target_warehouse": target_wh,
					"uom": pr_item.uom or pr_item.stock_uom,
					"item_scanned": item_scanned,
					"location_scanned": location_scanned,
					"verification_status": ver_status,
					"custom_recheck": 1 if is_recheck else 0,
					"custom_recheck_status": rec_info.get("custom_recheck_status", "Pending"),
					"custom_recheck_reason": rec_info.get("custom_recheck_reason", ""),
				})
	else:
		res = get_items_from_purchase_receipt(receipt_name)
		raw_items = res.get("items", [])
		for itm in raw_items:
			rec_info = pr_recheck_info.get(itm.get("purchase_receipt_item")) or {}
			is_recheck = bool(rec_info.get("custom_recheck")) or (rec_info.get("custom_recheck_status") == "Needs Recheck")
			itm["custom_recheck"] = 1 if is_recheck else 0
			itm["custom_recheck_status"] = rec_info.get("custom_recheck_status", "Pending")
			itm["custom_recheck_reason"] = rec_info.get("custom_recheck_reason", "")
			items_data.append(itm)

	for itm in items_data:
		item_code = itm.get("item_code")
		if item_code:
			locs = get_item_storage_locations(item_code, company=pr.company)
			itm["available_bins"] = [
				{
					"warehouse": l.default_storage_warehouse,
					"priority": l.priority or 1,
					"is_default": bool(l.get("is_default")),
				}
				for l in locs
				if l.default_storage_warehouse
			]
		else:
			itm["available_bins"] = []

	has_recheck = any(
		bool(rec.get("custom_recheck")) or (rec.get("custom_recheck_status") == "Needs Recheck")
		for rec in pr_recheck_info.values()
	)
	is_sc_submitted = bool(confirmed_sc and not draft_sc)
	is_read_only = bool((is_sc_submitted or pr.docstatus == 1) and not has_recheck)

	return {
		"receipt_name": pr.name,
		"supplier": pr.supplier,
		"company": pr.company,
		"draft_sc": latest_sc_name,
		"is_read_only": is_read_only,
		"is_submitted": is_sc_submitted,
		"has_recheck": has_recheck,
		"items": items_data,
	}


@frappe.whitelist()
def resolve_barcode(barcode, company=None):
	"""Resolves a scanned barcode (Item or Warehouse)."""
	return resolve_scanned_barcode(barcode, company)


@frappe.whitelist()
def get_next_bin(item_code, company=None, exclude_warehouses=None):
	"""Returns the next priority warehouse for an item."""
	next_wh = get_item_next_priority_storage_warehouse(
		item_code=item_code,
		company=company,
		exclude_warehouses=exclude_warehouses,
	)
	return {"warehouse": next_wh}


@frappe.whitelist()
def get_item_bins(item_code, company=None):
	"""Returns all priority warehouses configured for an item."""
	locations = get_item_storage_locations(item_code, company=company)
	return locations


@frappe.whitelist()
def submit_stock_confirmation(receipt_name, items):
	"""Saves and Submits Stock Confirmation directly from the mobile HHT interface."""
	if not receipt_name:
		frappe.throw(_("Receipt name is required."))

	if isinstance(items, str):
		items = json.loads(items)

	if not items:
		frappe.throw(_("At least one item row is required."))

	# Enforce all items verified before submitting
	unverified_items = [
		itm.get("item_code") or itm.get("item_name") or "Item"
		for itm in items
		if not (cint(itm.get("item_scanned")) and cint(itm.get("location_scanned")))
	]
	if unverified_items:
		frappe.throw(
			_("All items must be verified before submitting Stock Confirmation. Pending items: {0}").format(
				", ".join(unverified_items)
			)
		)

	pr = frappe.get_doc("Purchase Receipt", receipt_name)
	if pr.docstatus != 0:
		frappe.throw(_("Purchase Receipt {0} is not in Draft mode.").format(receipt_name))

	# Block submission if receipt is already submitted and has no pending recheck items
	confirmed_sc = frappe.db.get_value(
		"Stock Confirmation",
		{"purchase_receipt": receipt_name, "docstatus": 1},
		"name",
	)
	draft_sc = frappe.db.get_value(
		"Stock Confirmation",
		{"purchase_receipt": receipt_name, "docstatus": 0},
		"name",
	)
	has_recheck = any(cint(row.get("custom_recheck")) for row in pr.items)

	if confirmed_sc and not draft_sc and not has_recheck:
		frappe.throw(_("Purchase Receipt {0} putaway confirmation is already submitted and locked.").format(receipt_name))

	# Find existing draft Stock Confirmation or create new
	existing_sc = frappe.db.get_value(
		"Stock Confirmation",
		{"purchase_receipt": receipt_name, "docstatus": 0},
		"name",
	)

	if existing_sc:
		sc_doc = frappe.get_doc("Stock Confirmation", existing_sc)
		sc_doc.items = []
	else:
		sc_doc = frappe.new_doc("Stock Confirmation")
		sc_doc.purchase_receipt = receipt_name
		sc_doc.supplier = pr.supplier
		sc_doc.company = pr.company
		sc_doc.posting_date = nowdate()
		sc_doc.posting_time = nowtime()

	for itm in items:
		rec_qty = flt(itm.get("received_qty"))
		if rec_qty <= 0:
			frappe.throw(
				_("Item {0}: Received Qty must be greater than zero.").format(
					itm.get("item_code")
				)
			)

		target_wh = itm.get("accepted_warehouse") or itm.get("target_warehouse")
		if not target_wh:
			frappe.throw(
				_("Item {0}: Accepted Warehouse is required.").format(
					itm.get("item_code")
				)
			)

		item_scanned = cint(itm.get("item_scanned"))
		location_scanned = cint(itm.get("location_scanned"))

		if item_scanned and location_scanned:
			ver_status = "Putaway Verified"
		elif item_scanned:
			ver_status = "Item Scanned"
		elif location_scanned:
			ver_status = "Location Scanned"
		else:
			ver_status = "Pending"

		sc_doc.append("items", {
			"purchase_receipt_item": itm.get("purchase_receipt_item"),
			"item_code": itm.get("item_code"),
			"item_name": itm.get("item_name"),
			"received_qty": rec_qty,
			"confirmed_qty": rec_qty,
			"qty": rec_qty,
			"pr_received_qty": flt(itm.get("pr_received_qty")) or rec_qty,
			"accepted_warehouse": target_wh,
			"target_warehouse": target_wh,
			"uom": itm.get("uom"),
			"item_scanned": item_scanned,
			"location_scanned": location_scanned,
			"verification_status": ver_status,
		})

	sc_doc.flags.ignore_permissions = True
	sc_doc.save()
	sc_doc.submit()

	# Clear recheck status strictly on PR items confirmed in this submission and sync recheck table once
	try:
		from warehouse_management_integration.api.recheck import _sync_recheck_rows_on_doc

		submitted_pr_items = {
			row.purchase_receipt_item for row in sc_doc.items if row.purchase_receipt_item
		}
		fallback_item_codes = {
			row.item_code
			for row in sc_doc.items
			if not row.purchase_receipt_item and row.item_code
		}

		pr_doc = frappe.get_doc("Purchase Receipt", receipt_name)
		for pr_itm in pr_doc.items:
			is_confirmed = (pr_itm.name in submitted_pr_items) or (
				pr_itm.item_code in fallback_item_codes
			)
			if is_confirmed:
				pr_itm.custom_recheck = 0
				pr_itm.custom_recheck_status = "Confirmed"
				pr_itm.custom_recheck_reason = ""

		for r in pr_doc.get("custom_recheck_items", []):
			if (r.purchase_receipt_item in submitted_pr_items) or (
				not r.purchase_receipt_item and r.item_code in fallback_item_codes
			):
				r.recheck_reason = ""

		_sync_recheck_rows_on_doc(pr_doc)
		pr_doc.flags.ignore_permissions = True
		pr_doc.flags.ignore_validate = True
		pr_doc.save()
	except Exception as e:
		frappe.log_error(title="Submit SC PR Sync Error", message=str(e))

	return {
		"success": True,
		"stock_confirmation": sc_doc.name,
		"purchase_receipt": receipt_name,
		"message": _("Stock Confirmation {0} submitted. Purchase Receipt {1} updated successfully.").format(
			sc_doc.name, receipt_name
		),
	}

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


def _get_user_permitted_values(doctype, user=None, applicable_doctypes=("Purchase Receipt", "Stock Confirmation")):
	"""Returns set of allowed doc names from User Permissions for doctype, or None if unrestricted."""
	user = user or frappe.session.user
	if user == "Administrator" or frappe.flags.ignore_permissions:
		return None

	user_perms = frappe.permissions.get_user_permissions(user) or {}
	perms = user_perms.get(doctype) or []
	if not perms:
		return None

	allowed = {
		p.get("doc")
		for p in perms
		if p.get("doc") and (not p.get("applicable_for") or p.get("applicable_for") in applicable_doctypes)
	}
	return allowed if allowed else None


@frappe.whitelist()
def get_pending_receipts():
	"""Returns Draft Purchase Receipts (scanned or unscanned) restricted to user's permitted warehouses."""
	allowed_warehouses = _get_user_permitted_values("Warehouse")
	allowed_companies = _get_user_permitted_values("Company")

	conditions = ["pr.docstatus = 0", "pr.is_return = 0"]
	params = {}

	if allowed_companies is not None:
		conditions.append("pr.company IN %(allowed_companies)s")
		params["allowed_companies"] = tuple(allowed_companies)

	if allowed_warehouses is not None:
		conditions.append(
			"""(
				(COALESCE(pr.set_warehouse, '') != '' AND pr.set_warehouse IN %(allowed_warehouses)s)
				OR EXISTS (
					SELECT 1 FROM `tabPurchase Receipt Item` pri
					WHERE pri.parent = pr.name
					  AND COALESCE(pri.warehouse, '') != ''
					  AND pri.warehouse IN %(allowed_warehouses)s
				)
			)"""
		)
		params["allowed_warehouses"] = tuple(allowed_warehouses)

	where_clause = " AND ".join(conditions)

	prs = frappe.db.sql(
		f"""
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
		WHERE {where_clause}
		ORDER BY pr.creation DESC
		LIMIT 50
		""",
		params,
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

	allowed_companies = _get_user_permitted_values("Company")
	if allowed_companies is not None and pr.company not in allowed_companies:
		frappe.throw(_("Not permitted to access Purchase Receipt {0}.").format(receipt_name), frappe.PermissionError)

	allowed_warehouses = _get_user_permitted_values("Warehouse")
	if allowed_warehouses is not None:
		pr_warehouses = {row.warehouse for row in pr.items if row.get("warehouse")}
		if pr.get("set_warehouse"):
			pr_warehouses.add(pr.set_warehouse)
		if pr_warehouses and not pr_warehouses.intersection(allowed_warehouses):
			frappe.throw(_("Not permitted to access Purchase Receipt {0}.").format(receipt_name), frappe.PermissionError)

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

				pr_rec_qty = (
					flt(row.pr_received_qty)
					if row.get("pr_received_qty") is not None
					else flt(row.received_qty)
				)
				items_data.append({
					"purchase_receipt_item": row.purchase_receipt_item,
					"item_code": row.item_code,
					"item_name": row.item_name,
					"received_qty": flt(row.received_qty),
					"pr_received_qty": pr_rec_qty,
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
					) or get_item_default_storage_warehouse(
						pr_item.item_code, company=pr.company, reference_doctype="Purchase Receipt"
					)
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
						pr_item.item_code, company=pr.company, reference_doctype="Purchase Receipt"
					)
					item_scanned = 0
					location_scanned = 0
					ver_status = "Pending"

				if matched_sc and matched_sc.get("pr_received_qty") is not None:
					pr_rec_qty = flt(matched_sc.pr_received_qty)
				else:
					pr_rec_qty = qty

				items_data.append({
					"purchase_receipt_item": pr_item.name,
					"item_code": pr_item.item_code,
					"item_name": pr_item.item_name,
					"received_qty": qty,
					"pr_received_qty": pr_rec_qty,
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
				and (allowed_warehouses is None or l.default_storage_warehouse in allowed_warehouses)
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
	"""Returns the next priority warehouse for an item permitted to the current user."""
	allowed_warehouses = _get_user_permitted_values("Warehouse")
	locs = get_item_storage_locations(item_code, company=company)
	if isinstance(exclude_warehouses, str):
		try:
			exclude_warehouses = frappe.parse_json(exclude_warehouses)
		except Exception:
			exclude_warehouses = [exclude_warehouses]
	exclude_set = set(exclude_warehouses or [])

	permitted_locs = [
		l
		for l in locs
		if l.default_storage_warehouse
		and (allowed_warehouses is None or l.default_storage_warehouse in allowed_warehouses)
	]
	for loc in permitted_locs:
		if loc.default_storage_warehouse not in exclude_set:
			return {"warehouse": loc.default_storage_warehouse}

	if permitted_locs:
		return {"warehouse": permitted_locs[-1].default_storage_warehouse or permitted_locs[0].default_storage_warehouse}

	next_wh = get_item_next_priority_storage_warehouse(
		item_code=item_code,
		company=company,
		exclude_warehouses=list(exclude_set),
	)
	if allowed_warehouses is not None and next_wh not in allowed_warehouses:
		return {"warehouse": None}
	return {"warehouse": next_wh}


@frappe.whitelist()
def get_item_bins(item_code, company=None):
	"""Returns all priority warehouses configured for an item permitted to the current user."""
	allowed_warehouses = _get_user_permitted_values("Warehouse")
	locations = get_item_storage_locations(item_code, company=company)
	if allowed_warehouses is not None:
		return [
			l
			for l in locations
			if l.default_storage_warehouse and l.default_storage_warehouse in allowed_warehouses
		]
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

	allowed_companies = _get_user_permitted_values("Company")
	if allowed_companies is not None and pr.company not in allowed_companies:
		frappe.throw(
			_("Not permitted to access Purchase Receipt {0}.").format(receipt_name),
			frappe.PermissionError,
		)

	allowed_warehouses = _get_user_permitted_values("Warehouse")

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
		if allowed_warehouses is not None and target_wh not in allowed_warehouses:
			frappe.throw(
				_("Not permitted to confirm putaway into warehouse {0}.").format(target_wh),
				frappe.PermissionError,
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

		pr_rec_qty = (
			flt(itm.get("pr_received_qty"))
			if itm.get("pr_received_qty") is not None
			else rec_qty
		)
		sc_doc.append("items", {
			"purchase_receipt_item": itm.get("purchase_receipt_item"),
			"item_code": itm.get("item_code"),
			"item_name": itm.get("item_name"),
			"received_qty": rec_qty,
			"confirmed_qty": rec_qty,
			"qty": rec_qty,
			"pr_received_qty": pr_rec_qty,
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

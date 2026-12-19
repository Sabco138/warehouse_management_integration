# Copyright (c) 2026, Angel and contributors
# For license information, please see license.txt

import re

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, nowtime
from warehouse_management_integration.api.item import (
	get_item_default_storage_warehouse,
)


class StockConfirmation(Document):
	def validate(self):
		self.set_defaults()
		self.validate_purchase_receipt()
		self.validate_items()

	def set_defaults(self):
		if not self.get("status"):
			self.status = "Draft"
		if not self.get("posting_date"):
			self.posting_date = frappe.utils.nowdate()
		if not self.get("posting_time"):
			self.posting_time = nowtime()
			
	def validate_purchase_receipt(self):
		if not self.get("purchase_receipt"):
			frappe.throw(_("Please select a Purchase Receipt."))


		pr = frappe.db.get_value(
			"Purchase Receipt",
			self.purchase_receipt,
			["name", "docstatus", "supplier", "company"],
			as_dict=True,
		)
		if not pr:
			frappe.throw(_("Purchase Receipt {0} not found.").format(self.purchase_receipt))
		if pr.docstatus != 0:
			frappe.throw(
				_("Purchase Receipt {0} must be in Draft mode.").format(
					self.purchase_receipt
				)
			)


		if not self.get("supplier") and pr.supplier:
			self.supplier = pr.supplier
		if not self.get("company") and pr.company:
			self.company = pr.company

	def validate_items(self):
		if not self.get("items"):
			frappe.throw(_("At least one item row is required in Stock Confirmation."))

		items_by_key = {}
		for row in self.items:
			if not row.get("item_code"):
				frappe.throw(_("Row #{0}: Item Code is mandatory.").format(row.idx))

			rec_qty = flt(row.get("received_qty"))
			if rec_qty <= 0:
				frappe.throw(
					_("Row #{0} ({1}): Received Qty must be greater than zero.").format(
						row.idx, row.get("item_code")
					)
				)

			row.confirmed_qty = rec_qty
			row.qty = rec_qty

			key = row.get("purchase_receipt_item") or row.get("item_code")
			if key not in items_by_key:
				items_by_key[key] = {
					"item_code": row.get("item_code"),
					"pr_received_qty": flt(row.get("pr_received_qty")),
					"total_received_qty": 0,
					"rows": [],
				}
			items_by_key[key]["total_received_qty"] += rec_qty
			items_by_key[key]["rows"].append(row)

			target_wh = row.get("accepted_warehouse") or row.get("target_warehouse")
			if not target_wh:
				target_wh = get_item_default_storage_warehouse(
					item_code=row.get("item_code"),
					company=self.get("company"),
				)
				if target_wh:
					row.accepted_warehouse = target_wh
					row.target_warehouse = target_wh

			if not target_wh:
				frappe.throw(
					_("Row #{0} ({1}): Accepted Warehouse is mandatory.").format(
						row.idx, row.get("item_code")
					)
				)

			row.accepted_warehouse = target_wh
			row.target_warehouse = target_wh

			is_group = frappe.db.get_value("Warehouse", target_wh, "is_group")
			if is_group:
				frappe.throw(
					_(
						"Row #{0} ({1}): Accepted Warehouse {2} is a Group Warehouse. Please select a leaf warehouse."
					).format(row.idx, row.get("item_code"), target_wh)
				)

	def before_submit(self):
		unverified = []
		for row in self.items:
			if not (cint(row.item_scanned) and cint(row.location_scanned)):
				unverified.append(f"Row #{row.idx} ({row.item_code})")
		if unverified:
			frappe.throw(
				_(
					"All items must be verified (both Item Scanned and Location Scanned) before submission. Pending: {0}"
				).format(", ".join(unverified))
			)

	def on_submit(self):
		if self.meta.has_field("status"):
			self.db_set("status", "Confirmed")
		self.update_purchase_receipt()

	def on_cancel(self):
		if self.meta.has_field("status"):
			self.db_set("status", "Cancelled")

	def update_purchase_receipt(self):
		if not self.get("purchase_receipt"):
			return

		pr = frappe.get_doc("Purchase Receipt", self.purchase_receipt)

		if pr.docstatus != 0:
			return

		# Map SC rows primarily by exact purchase_receipt_item; keep unlinked rows queued by item_code
		sc_by_pr_item = {}
		sc_by_item_code = {}
		for row in self.items:
			pr_item_key = row.get("purchase_receipt_item")
			if pr_item_key:
				sc_by_pr_item.setdefault(pr_item_key, []).append(row)
			elif row.get("item_code"):
				sc_by_item_code.setdefault(row.item_code, []).append(row)

		pr_item_names = {pr_item.name for pr_item in pr.items if pr_item.name}
		updated = False
		pending_split_links = []

		for pr_item in list(pr.items):
			sc_rows = sc_by_pr_item.get(pr_item.name)
			if not sc_rows and sc_by_item_code.get(pr_item.item_code):
				# Consume one unlinked item_code group at a time so duplicate item rows stay independent
				sc_rows = [sc_by_item_code[pr_item.item_code].pop(0)]

			if not sc_rows:
				continue

			# If legacy SC rows share a purchase_receipt_item that already exists as multiple PR rows,
			# only keep rows not already represented unless this PR row is actually splitting now
			first_sc_row = sc_rows[0]
			if not first_sc_row.get("purchase_receipt_item") and pr_item.name:
				first_sc_row.purchase_receipt_item = pr_item.name
				if first_sc_row.name:
					frappe.db.set_value(
						"Stock Confirmation Item",
						first_sc_row.name,
						"purchase_receipt_item",
						pr_item.name,
						update_modified=False,
					)

			target_wh = first_sc_row.get("target_warehouse") or first_sc_row.get(
				"accepted_warehouse"
			)
			if target_wh and pr_item.warehouse != target_wh:
				pr_item.warehouse = target_wh
				updated = True

			first_confirmed_qty = flt(first_sc_row.received_qty) or flt(first_sc_row.confirmed_qty)
			if first_confirmed_qty and flt(pr_item.qty) != first_confirmed_qty:
				conversion_factor = flt(pr_item.conversion_factor) or 1.0
				pr_item.qty = first_confirmed_qty
				pr_item.received_qty = first_confirmed_qty + flt(pr_item.rejected_qty)
				pr_item.stock_qty = first_confirmed_qty * conversion_factor
				pr_item.received_stock_qty = pr_item.received_qty * conversion_factor
				if pr_item.rate:
					pr_item.amount = first_confirmed_qty * flt(pr_item.rate)
				updated = True

			# If item was split into multiple rows, clone pr_item for subsequent rows
			if len(sc_rows) > 1:
				for split_sc_row in sc_rows[1:]:
					# Guard: if split_sc_row already points to an existing distinct PR row, don't duplicate
					if (
						split_sc_row.get("purchase_receipt_item")
						and split_sc_row.purchase_receipt_item != pr_item.name
						and split_sc_row.purchase_receipt_item in pr_item_names
					):
						continue

					split_wh = split_sc_row.get("target_warehouse") or split_sc_row.get(
						"accepted_warehouse"
					)
					split_qty = flt(split_sc_row.received_qty) or flt(split_sc_row.confirmed_qty)
					conversion_factor = flt(pr_item.conversion_factor) or 1.0

					item_dict = pr_item.as_dict()
					for k in [
						"name",
						"creation",
						"modified",
						"modified_by",
						"owner",
						"idx",
						"parent",
						"parentfield",
						"parenttype",
					]:
						item_dict.pop(k, None)

					item_dict["qty"] = split_qty
					item_dict["received_qty"] = split_qty
					item_dict["rejected_qty"] = 0
					item_dict["stock_qty"] = split_qty * conversion_factor
					item_dict["received_stock_qty"] = split_qty * conversion_factor
					item_dict["warehouse"] = split_wh
					if pr_item.rate:
						item_dict["amount"] = split_qty * flt(pr_item.rate)
					appended_pr_row = pr.append("items", item_dict)
					pending_split_links.append((split_sc_row, appended_pr_row))
					updated = True

		if updated:
			# Mark split SC rows as 0 pr_received_qty before pr.save() so PR Recheck sync sets PR Qty = 0 on splits
			for split_sc_row, _appended_pr_row in pending_split_links:
				split_sc_row.pr_received_qty = 0.0
				if split_sc_row.name:
					frappe.db.set_value(
						"Stock Confirmation Item",
						split_sc_row.name,
						"pr_received_qty",
						0.0,
						update_modified=False,
					)

			pr.flags.ignore_permissions = True
			pr.save()

			# Link each newly created split PR row back to its Stock Confirmation row 1-to-1
			for split_sc_row, appended_pr_row in pending_split_links:
				if appended_pr_row.name:
					split_sc_row.purchase_receipt_item = appended_pr_row.name
					if split_sc_row.name:
						frappe.db.set_value(
							"Stock Confirmation Item",
							split_sc_row.name,
							{
								"purchase_receipt_item": appended_pr_row.name,
								"pr_received_qty": 0.0,
							},
							update_modified=False,
						)

			if pending_split_links:
				from warehouse_management_integration.api.recheck import _sync_recheck_rows_on_doc

				_sync_recheck_rows_on_doc(pr)
				pr.flags.ignore_permissions = True
				pr.flags.ignore_validate = True
				pr.save()

			frappe.msgprint(
				_(
					"Linked Purchase Receipt <b>{0}</b> has been updated with confirmed storage bins (Draft mode)."
				).format(pr.name),
				indicator="green",
				alert=True,
			)


@frappe.whitelist()
def get_items_from_purchase_receipt(purchase_receipt):
	"""Fetches accepted items from the selected Draft Purchase Receipt and resolves default storage bins."""
	if not purchase_receipt:
		return {}

	pr = frappe.get_doc("Purchase Receipt", purchase_receipt)
	if not pr:
		frappe.throw(_("Purchase Receipt {0} not found.").format(purchase_receipt))

	if pr.docstatus != 0:
		frappe.throw(
			_("Purchase Receipt {0} is not in Draft mode. Please select a Draft Purchase Receipt.").format(
				purchase_receipt
			)
		)

	items_data = []
	for pr_item in pr.items:
		# Only process accepted items with received/accepted qty > 0
		qty = flt(pr_item.qty) or flt(pr_item.received_qty)
		if qty <= 0:
			continue

		# Resolve target putaway storage bin from Item Storage Location
		target_bin = get_item_default_storage_warehouse(
			item_code=pr_item.item_code,
			company=pr.company,
			warehouse_group=pr_item.warehouse,
		)

		if not target_bin:
			# Fallback to the PR warehouse if it is already a leaf bin
			wh_is_group = frappe.db.get_value("Warehouse", pr_item.warehouse, "is_group")
			if not wh_is_group:
				target_bin = pr_item.warehouse

		items_data.append(
			{
				"purchase_receipt_item": pr_item.name,
				"item_code": pr_item.item_code,
				"item_name": pr_item.item_name,
				"received_qty": qty,
				"pr_received_qty": qty,
				"confirmed_qty": qty,
				"qty": qty,
				"item_scanned": 0,
				"location_scanned": 0,
				"verification_status": "Pending",
				"scanned_bin": "",
				"uom": pr_item.uom or pr_item.stock_uom,
				"stock_uom": pr_item.stock_uom,
				"conversion_factor": pr_item.conversion_factor or 1,
				"source_warehouse": pr_item.warehouse,
				"accepted_warehouse": target_bin or pr_item.warehouse,
				"target_warehouse": target_bin or pr_item.warehouse,
				"batch_no": pr_item.batch_no,
				"serial_no": pr_item.serial_no,
				"description": pr_item.description,
			}
		)

	return {
		"supplier": pr.supplier,
		"company": pr.company,
		"items": items_data,
	}


@frappe.whitelist()
def resolve_scanned_barcode(barcode, company=None):
	"""Resolves a scanned barcode or QR code.
	Can match:
	1. Physical Warehouse / Bin
	2. Item Barcode (tabItem Barcode)
	3. Item Code directly (tabItem)
	4. Serial No (tabSerial No)
	5. Batch No (tabBatch)
	"""
	barcode = (barcode or "").strip()
	if not barcode:
		return None

	# 1. Check if it matches a Warehouse (Bin scan)
	wh = frappe.db.get_value(
		"Warehouse",
		barcode,
		["name", "warehouse_name", "is_group", "company"],
		as_dict=True,
	)
	if not wh:
		wh_filters = {"warehouse_name": barcode, "disabled": 0}
		if company:
			wh_filters["company"] = company
		wh = frappe.db.get_value(
			"Warehouse",
			wh_filters,
			["name", "warehouse_name", "is_group", "company"],
			as_dict=True,
		)
	if wh:
		return {
			"type": "warehouse",
			"warehouse": wh.name,
			"warehouse_name": wh.warehouse_name,
			"is_group": wh.is_group,
			"company": wh.company,
		}

	# 2. Check if it matches an Item Barcode
	item_barcode = frappe.db.get_value(
		"Item Barcode",
		{"barcode": barcode},
		["parent as item_code", "uom"],
		as_dict=True,
	)
	if item_barcode:
		item_name = frappe.db.get_value("Item", item_barcode.item_code, "item_name")
		return {
			"type": "item",
			"item_code": item_barcode.item_code,
			"item_name": item_name,
			"uom": item_barcode.uom,
			"barcode": barcode,
		}

	# 3. Check if barcode is directly an Item Code
	item = frappe.db.get_value(
		"Item",
		barcode,
		["name as item_code", "item_name", "stock_uom as uom"],
		as_dict=True,
	)
	if item:
		return {
			"type": "item",
			"item_code": item.item_code,
			"item_name": item.item_name,
			"uom": item.uom,
			"barcode": barcode,
		}

	# 4. Check if it's a Serial No
	serial = frappe.db.get_value(
		"Serial No",
		barcode,
		["name as serial_no", "item_code", "batch_no"],
		as_dict=True,
	)
	if serial:
		item_name = frappe.db.get_value("Item", serial.item_code, "item_name")
		return {
			"type": "item",
			"item_code": serial.item_code,
			"item_name": item_name,
			"serial_no": serial.serial_no,
			"batch_no": serial.batch_no,
			"barcode": barcode,
		}

	# 5. Check if it's a Batch No
	batch = frappe.db.get_value(
		"Batch",
		barcode,
		["name as batch_no", "item as item_code"],
		as_dict=True,
	)
	if batch:
		item_name = frappe.db.get_value("Item", batch.item_code, "item_name")
		return {
			"type": "item",
			"item_code": batch.item_code,
			"item_name": item_name,
			"batch_no": batch.batch_no,
			"barcode": barcode,
		}

	# 6. Support formatted multi-field Location QR strings (e.g. "Item: ... | Location: BIN-A-1 - SB")
	loc_match = re.search(r"(?:^|\|)\s*Location\s*:\s*([^|]+)", barcode, re.IGNORECASE)
	if loc_match:
		loc_val = loc_match.group(1).strip()
		if loc_val and loc_val != barcode and loc_val.lower() != "not assigned":
			resolved_loc = resolve_scanned_barcode(loc_val, company)
			if resolved_loc:
				return resolved_loc

	return None


@frappe.whitelist()
def get_item_accepted_warehouses_query(
	doctype, txt, searchfield, start, page_len, filters, reference_doctype=None, **kwargs
):
	"""Custom search query for Accepted Warehouse in Stock Confirmation child table."""
	from warehouse_management_integration.api.item import get_item_warehouses_query

	return get_item_warehouses_query(
		doctype,
		txt,
		searchfield,
		start,
		page_len,
		filters,
		reference_doctype=reference_doctype or "Stock Confirmation",
		**kwargs,
	)


@frappe.whitelist()
def get_purchase_receipt_items_query(doctype, txt, searchfield, start, page_len, filters):
	"""Returns only items that belong to the selected Purchase Receipt."""
	purchase_receipt = None
	if isinstance(filters, dict):
		purchase_receipt = filters.get("purchase_receipt")

	if not purchase_receipt:
		return []

	return frappe.db.sql(
		"""
		SELECT DISTINCT pri.item_code, pri.item_name
		FROM `tabPurchase Receipt Item` pri
		WHERE pri.parent = %(purchase_receipt)s
		  AND (pri.item_code LIKE %(txt)s OR pri.item_name LIKE %(txt)s)
		ORDER BY pri.idx ASC
		LIMIT %(start)s, %(page_len)s
		""",
		{
			"purchase_receipt": purchase_receipt,
			"txt": f"%{txt}%",
			"start": cint(start),
			"page_len": cint(page_len) or 20,
		},
		as_dict=False,
	)
# Copyright (c) 2026, Angel and contributors
# For license information, please see license.txt

import frappe
from frappe.utils import flt
from warehouse_management_integration.warehouse_management_integration.doctype.internal_material_transfer.internal_material_transfer import (
	get_items_from_material_request,
	get_target_warehouse_group_from_mr,
)


def run_tests():
	frappe.flags.ignore_permissions = True
	print("=" * 60)
	print("Starting Internal Material Transfer Verification Tests")
	print("=" * 60)

	company = "Star Bottles"
	source_group = "Central Warehouse - SAB"
	target_group = "All Warehouses - SAB"
	transit_wh = "Goods In Transit - SAB"
	bin1 = "Bin-01 - SAB"
	bin2 = "Bin-02 - SAB"
	target_leaf = "Finished Goods - SAB"
	item_code = "0002"

	# 1. Ensure test stock exists in Bin 1 and Bin 2 under Central Warehouse
	print("\n[Step 1] Setting up initial stock in leaf bins...")
	# Check current stock
	b1_actual = flt(frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": bin1}, "actual_qty"))
	b2_actual = flt(frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": bin2}, "actual_qty"))

	if b1_actual < 60 or b2_actual < 40:
		# Create Stock Entry (Material Receipt) to stock bin1 and bin2
		se = frappe.new_doc("Stock Entry")
		se.purpose = "Material Receipt"
		se.stock_entry_type = "Material Receipt"
		se.company = company
		if b1_actual < 60:
			se.append("items", {
				"item_code": item_code,
				"qty": 60 - b1_actual,
				"t_warehouse": bin1,
				"basic_rate": 50.0,
			})
		if b2_actual < 40:
			se.append("items", {
				"item_code": item_code,
				"qty": 40 - b2_actual,
				"t_warehouse": bin2,
				"basic_rate": 50.0,
			})
		se.insert()
		se.submit()
		frappe.db.commit()
		print(f"Created initial stock via Stock Entry: {se.name}")

	b1_actual = flt(frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": bin1}, "actual_qty"))
	b2_actual = flt(frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": bin2}, "actual_qty"))
	print(f"Leaf bin stock verified: {bin1} = {b1_actual}, {bin2} = {b2_actual}")

	# 2. Create Material Request for Material Transfer
	print("\n[Step 2] Creating submitted Material Request (Material Transfer)...")
	mr = frappe.new_doc("Material Request")
	mr.material_request_type = "Material Transfer"
	mr.company = company
	mr.set_warehouse = target_leaf
	mr.append("items", {
		"item_code": item_code,
		"qty": 100.0,
		"warehouse": target_leaf,
		"schedule_date": frappe.utils.today(),
	})
	mr.insert()
	mr.submit()
	frappe.db.commit()
	print(f"Created Material Request: {mr.name} for 100 qty")

	# 3. Test get_target_warehouse_group_from_mr
	detected_group = get_target_warehouse_group_from_mr(mr.name)
	print(f"Detected target group warehouse: {detected_group}")

	# 4. Test get_items_from_material_request with multi-bin splitting
	print("\n[Step 3] Testing get_items_from_material_request (multi-bin split)...")
	items = get_items_from_material_request(
		material_request=mr.name,
		source_warehouse_group=source_group,
		target_warehouse_group=target_group,
	)
	print(f"Allocated rows count: {len(items)}")
	total_alloc_qty = 0.0
	for idx, row in enumerate(items, 1):
		print(f"  Row {idx}: Bin={row['source_bin']}, Req={row['requested_qty']}, Avail={row['available_qty']}, Transfer={row['transfer_qty']}, Diff={row['difference_qty']}")
		total_alloc_qty += flt(row["transfer_qty"])

	assert len(items) >= 2, f"Expected multi-bin split into at least 2 rows, got {len(items)}"
	assert total_alloc_qty == 100.0, f"Expected total transfer qty 100.0, got {total_alloc_qty}"
	print("Multi-bin allocation verified successfully!")

	# 5. Create and validate Internal Material Transfer document
	print("\n[Step 4] Creating Internal Material Transfer document...")
	imt = frappe.new_doc("Internal Material Transfer")
	imt.source_warehouse_group = source_group
	imt.target_warehouse_group = target_group
	imt.material_request = mr.name
	imt.company = company
	imt.in_transit_warehouse = transit_wh

	for row in items:
		imt.append("items", row)

	imt.insert()
	print(f"Internal Material Transfer saved as Draft: {imt.name}")
	assert imt.status == "Draft", f"Expected status Draft, got {imt.status}"

	# 6. Submit Internal Material Transfer and verify auto Stock Entry creation
	print("\n[Step 5] Submitting Internal Material Transfer...")
	imt.submit()
	frappe.db.commit()
	imt.reload()

	print(f"Status after submit: {imt.status}")
	print(f"Linked Stock Entry: {imt.stock_entry}")
	assert imt.status == "Transferred", f"Expected status Transferred, got {imt.status}"
	assert imt.stock_entry, "Expected stock_entry to be set on Internal Material Transfer"

	# 7. Verify the created Stock Entry
	se_doc = frappe.get_doc("Stock Entry", imt.stock_entry)
	print(f"\n[Step 6] Inspecting created Stock Entry: {se_doc.name}")
	print(f"  Purpose: {se_doc.purpose}")
	print(f"  Add to Transit: {se_doc.add_to_transit}")
	print(f"  To Warehouse: {se_doc.to_warehouse}")
	print(f"  DocStatus: {se_doc.docstatus} (1 = Submitted)")
	print(f"  Items count in Stock Entry: {len(se_doc.items)}")
	for idx, se_item in enumerate(se_doc.items, 1):
		print(f"    Item {idx}: {se_item.item_code} | Source: {se_item.s_warehouse} | Target: {se_item.t_warehouse} | Qty: {se_item.qty}")

	assert se_doc.docstatus == 1, f"Expected Stock Entry docstatus 1, got {se_doc.docstatus}"
	assert se_doc.purpose == "Material Transfer", f"Expected purpose Material Transfer, got {se_doc.purpose}"
	assert se_doc.add_to_transit == 1, f"Expected add_to_transit == 1, got {se_doc.add_to_transit}"
	assert se_doc.to_warehouse == transit_wh, f"Expected to_warehouse {transit_wh}, got {se_doc.to_warehouse}"
	assert len(se_doc.items) == len(items), "Stock entry item rows count mismatch"

	# 8. Test Shortfall Scenario (Requested > Available)
	print("\n[Step 7] Testing Shortfall Scenario (Shortage / Negative Difference)...")
	# At this point, Bin 1 and Bin 2 have 0 remaining stock of 0002 because all 100 was transferred out!
	# Let's add 50 units to Bin 1 only
	se_topup = frappe.new_doc("Stock Entry")
	se_topup.purpose = "Material Receipt"
	se_topup.stock_entry_type = "Material Receipt"
	se_topup.company = company
	se_topup.append("items", {
		"item_code": item_code,
		"qty": 50.0,
		"t_warehouse": bin1,
		"basic_rate": 50.0,
	})
	se_topup.insert()
	se_topup.submit()
	frappe.db.commit()

	# Create MR requesting 500 units when only ~100 is available across all bins
	mr_short = frappe.new_doc("Material Request")
	mr_short.material_request_type = "Material Transfer"
	mr_short.company = company
	mr_short.set_warehouse = target_leaf
	mr_short.append("items", {
		"item_code": item_code,
		"qty": 500.0,
		"warehouse": target_leaf,
		"schedule_date": frappe.utils.today(),
	})
	mr_short.insert()
	mr_short.submit()
	frappe.db.commit()

	items_short = get_items_from_material_request(
		material_request=mr_short.name,
		source_warehouse_group=source_group,
		target_warehouse_group=target_group,
	)
	print(f"Shortfall test allocated rows count: {len(items_short)}")
	total_short_xfer = 0.0
	total_short_req = 0.0
	for idx, row in enumerate(items_short, 1):
		print(f"  Row {idx}: Bin={row['source_bin']}, Req={row['requested_qty']}, Avail={row['available_qty']}, Transfer={row['transfer_qty']}, Diff={row['difference_qty']}")
		total_short_xfer += flt(row["transfer_qty"])
		total_short_req += flt(row["requested_qty"])

	total_diff = total_short_xfer - total_short_req
	print(f"Total transfer: {total_short_xfer}, Total req: {total_short_req}, Total shortage diff: {total_diff}")
	assert total_diff < 0, f"Expected shortage difference < 0, got {total_diff}"
	assert total_short_req == 500.0, f"Expected total requested 500.0, got {total_short_req}"
	print(f"Shortfall scenario verified: total shortfall is {total_diff}!")

	# Cleanup test transactions
	print("\n[Step 8] Cleaning up test transactions...")
	imt.cancel()
	mr.reload()
	mr.cancel()
	mr_short.reload()
	mr_short.cancel()
	frappe.db.commit()
	print("Test cleanup completed.")

	print("\n" + "=" * 60)
	print("ALL TESTS PASSED SUCCESSFULLY!")
	print("=" * 60)


if __name__ == "__main__":
	run_tests()

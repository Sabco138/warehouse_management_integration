// Copyright (c) 2026, Angel and contributors
// For license information, please see license.txt

frappe.ui.form.on("Stock Confirmation", {
	setup: function (frm) {
		// Clear stale user-defined GridView settings so hidden columns (Target Storage Bin, Qty) never appear
		if (frappe.boot?.user?.user_settings?.["Stock Confirmation"]?.GridView) {
			delete frappe.boot.user.user_settings["Stock Confirmation"].GridView;
		}
		if (frm.fields_dict.items?.grid?.user_defined_columns) {
			frm.fields_dict.items.grid.user_defined_columns = null;
		}

		// Only show draft Purchase Receipts
		frm.set_query("purchase_receipt", function () {
			return {
				filters: {
					docstatus: 0,
					company: frm.doc.company || undefined,
				},
			};
		});

		// Only allow items that belong to the selected Purchase Receipt
		frm.set_query("item_code", "items", function (doc, cdt, cdn) {
			return {
				query: "warehouse_management_integration.warehouse_management_integration.doctype.stock_confirmation.stock_confirmation.get_purchase_receipt_items_query",
				filters: {
					purchase_receipt: doc.purchase_receipt || "",
				},
			};
		});

		// Filter Accepted Warehouse based on the particular item's configured storage locations
		frm.set_query("accepted_warehouse", "items", function (doc, cdt, cdn) {
			let row = locals[cdt] && locals[cdt][cdn];
			return {
				query: "warehouse_management_integration.warehouse_management_integration.doctype.stock_confirmation.stock_confirmation.get_item_accepted_warehouses_query",
				filters: {
					item_code: row ? row.item_code : "",
					company: (doc && doc.company) || frm.doc.company || undefined,
					doctype: (doc && doc.doctype) || frm.doc.doctype || "Stock Confirmation",
				},
			};
		});

		frm.set_query("target_warehouse", "items", function () {
			return {
				filters: {
					is_group: 0,
					disabled: 0,
					company: frm.doc.company || undefined,
				},
			};
		});

		frm.set_query("scanned_bin", "items", function () {
			return {
				filters: {
					is_group: 0,
					disabled: 0,
					company: frm.doc.company || undefined,
				},
			};
		});
	},

	refresh: function (frm) {
		if (frm.fields_dict.items?.grid) {
			if (frm.fields_dict.items.grid.user_defined_columns) {
				frm.fields_dict.items.grid.user_defined_columns = null;
			}
			frm.fields_dict.items.grid.setup_visible_columns();
		}

		// Ensure the items child table is visible and remove any leftover cards container
		frm.set_df_property("items", "hidden", 0);
		$("#sc-cards-container").remove();

		if (frm.doc.docstatus === 0 && frm.doc.purchase_receipt) {
			frm.add_custom_button(
				__("Fetch PR Items"),
				function () {
					fetch_items_from_pr(frm);
				},
				__("Actions")
			);
		}

		if (frm.doc.purchase_receipt) {
			frm.add_custom_button(
				__("View Purchase Receipt"),
				function () {
					frappe.set_route("Form", "Purchase Receipt", frm.doc.purchase_receipt);
				}
			);
		}

		// Auto-focus barcode scanner field when document is open in draft
		if (frm.doc.docstatus === 0) {
			setTimeout(function () {
				frm.fields_dict.scan_barcode?.$input?.focus();
			}, 300);
		}

		// Unlock AudioContext on first user interaction
		$(document).one("click keydown", function () {
			get_audio_context();
		});
	},

	purchase_receipt: function (frm) {
		if (frm.doc.purchase_receipt) {
			fetch_items_from_pr(frm);
		} else {
			frm.clear_table("items");
			frm.refresh_field("items");
			frm.set_value("supplier", "");
		}
	},

	scan_barcode: function (frm) {
		let val = (frm.doc.scan_barcode || "").trim();
		if (!val) return;

		// Clear field immediately so operator can scan continuously
		frm.set_value("scan_barcode", "");

		frappe.call({
			method:
				"warehouse_management_integration.warehouse_management_integration.doctype.stock_confirmation.stock_confirmation.resolve_scanned_barcode",
			args: {
				barcode: val,
				company: frm.doc.company,
			},
			callback: function (r) {
				if (r && r.message) {
					handle_barcode_scan_result(frm, r.message, val);
				} else {
					play_audio_beep(false);
					frappe.show_alert(
						{
							message: __("Barcode <b>{0}</b> was not recognized as an Item or Warehouse.", [val]),
							indicator: "red",
						},
						5
					);
				}
				// Re-focus the scanner input
				frm.fields_dict.scan_barcode?.$input?.focus();
			},
		});
	},
});

frappe.ui.form.on("Stock Confirmation Item", {
	items_add: function (frm) {
		// Child row added
	},

	items_remove: function (frm) {
		// Child row removed
	},

	item_code: function (frm, cdt, cdn) {
		let row = locals[cdt][cdn];
		if (!row.item_code) return;

		// Check if this item is already present in another row from the Purchase Receipt
		let existing_rows = (frm.doc.items || []).filter(
			(r) => r.item_code === row.item_code && r.name !== row.name
		);

		if (existing_rows.length > 0) {
			let first_row = existing_rows[0];

			// Calculate remaining unallocated qty from total received qty
			let total_received_so_far = 0;
			existing_rows.forEach((r) => {
				total_received_so_far += flt(r.received_qty);
			});
			let pr_total = flt(first_row.pr_received_qty) || flt(first_row.received_qty);
			let remaining_qty = Math.max(0, pr_total - total_received_so_far);

			// Collect already used warehouses for this item
			let used_warehouses = [];
			existing_rows.forEach((r) => {
				let wh = r.target_warehouse || r.accepted_warehouse;
				if (wh && !used_warehouses.includes(wh)) {
					used_warehouses.push(wh);
				}
			});

			// Resolve the NEXT priority storage location from Item Storage Location
			frappe.call({
				method: "warehouse_management_integration.api.item.get_item_next_priority_storage_warehouse",
				args: {
					item_code: row.item_code,
					company: frm.doc.company,
					exclude_warehouses: used_warehouses,
				},
				callback: function (r) {
					let next_wh = r.message || first_row.accepted_warehouse;

					// Assign directly to in-memory child row object
					row.purchase_receipt_item = first_row.purchase_receipt_item;
					row.item_name = first_row.item_name;
					row.uom = first_row.uom;
					row.stock_uom = first_row.stock_uom;
					row.conversion_factor = first_row.conversion_factor || 1;
					row.description = first_row.description;
					row.pr_received_qty = pr_total;
					row.received_qty = remaining_qty;
					row.confirmed_qty = remaining_qty;
					row.qty = remaining_qty;
					row.accepted_warehouse = next_wh;
					row.target_warehouse = next_wh;
					row.scanned_bin = "";
					row.item_scanned = 0;
					row.location_scanned = 0;
					row.verification_status = "Pending";

					// Update via set_value field-by-field to ensure form is marked dirty
					frappe.model.set_value(cdt, cdn, "purchase_receipt_item", first_row.purchase_receipt_item);
					frappe.model.set_value(cdt, cdn, "item_name", first_row.item_name);
					frappe.model.set_value(cdt, cdn, "uom", first_row.uom);
					frappe.model.set_value(cdt, cdn, "stock_uom", first_row.stock_uom);
					frappe.model.set_value(cdt, cdn, "conversion_factor", first_row.conversion_factor || 1);
					frappe.model.set_value(cdt, cdn, "description", first_row.description);
					frappe.model.set_value(cdt, cdn, "pr_received_qty", pr_total);
					frappe.model.set_value(cdt, cdn, "received_qty", remaining_qty);
					frappe.model.set_value(cdt, cdn, "confirmed_qty", remaining_qty);
					frappe.model.set_value(cdt, cdn, "accepted_warehouse", next_wh);
					frappe.model.set_value(cdt, cdn, "target_warehouse", next_wh);
					frappe.model.set_value(cdt, cdn, "scanned_bin", "");
					frappe.model.set_value(cdt, cdn, "item_scanned", 0);
					frappe.model.set_value(cdt, cdn, "location_scanned", 0);
					frappe.model.set_value(cdt, cdn, "verification_status", "Pending");
					frappe.model.set_value(cdt, cdn, "qty", remaining_qty);

					// Refresh items table in DOM
					frm.refresh_field("items");
					let grid = frm.fields_dict.items?.grid;
					let grid_row = grid?.grid_rows_by_docname?.[cdn];
					if (grid_row) {
						grid_row.refresh();
					}
				},
			});
		} else {
			if (!frm.doc.purchase_receipt) {
				frappe.show_alert({
					message: __("Please select a Purchase Receipt first."),
					indicator: "orange",
				}, 4);
				frappe.model.set_value(cdt, cdn, "item_code", "");
				return;
			}
			frappe.show_alert({
				message: __(
					"Item <b>{0}</b> is not part of Purchase Receipt <b>{1}</b>.",
					[row.item_code, frm.doc.purchase_receipt]
				),
				indicator: "orange",
			}, 5);
			frappe.model.set_value(cdt, cdn, "item_code", "");
		}
	},

	accepted_warehouse: function (frm, cdt, cdn) {
		let row = locals[cdt][cdn];
		if (!row) return;

		// Keep hidden target_warehouse in sync with accepted_warehouse
		row.target_warehouse = row.accepted_warehouse;
		frappe.model.set_value(cdt, cdn, "target_warehouse", row.accepted_warehouse);

		// If user cleared accepted warehouse using the close button ("x")
		if (!row.accepted_warehouse) {
			frappe.model.set_value(cdt, cdn, {
				location_scanned: 0,
				verification_status: cint(row.item_scanned) ? "Item Scanned" : "Pending",
			});
			frm.refresh_field("items");
			return;
		}

		// If scanned_bin was already scanned, re-evaluate match against new accepted_warehouse
		if (row.scanned_bin) {
			if (row.scanned_bin === row.accepted_warehouse) {
				let new_status = cint(row.item_scanned) ? "Putaway Verified" : "Location Scanned";
				frappe.model.set_value(cdt, cdn, {
					location_scanned: 1,
					verification_status: new_status,
				});
				play_audio_beep(true);
			} else {
				frappe.model.set_value(cdt, cdn, {
					location_scanned: 0,
					verification_status: "Location Mismatch",
				});
				play_audio_beep(false);
			}
		}
		frm.refresh_field("items");
	},

	item_scanned: function (frm, cdt, cdn) {
		let row = locals[cdt][cdn];
		let is_scanned = cint(row.item_scanned);
		let is_loc = cint(row.location_scanned);
		let new_status = is_scanned
			? (is_loc ? "Putaway Verified" : "Item Scanned")
			: (is_loc ? "Location Scanned" : "Pending");

		frappe.model.set_value(cdt, cdn, "verification_status", new_status);
		frm.refresh_field("items");
	},

	location_scanned: function (frm, cdt, cdn) {
		let row = locals[cdt][cdn];
		let is_scanned = cint(row.item_scanned);
		let is_loc = cint(row.location_scanned);
		let new_status = is_loc
			? (is_scanned ? "Putaway Verified" : "Location Scanned")
			: (is_scanned ? "Item Scanned" : "Pending");

		frappe.model.set_value(cdt, cdn, "verification_status", new_status);
		frm.refresh_field("items");
	},

	received_qty: function (frm, cdt, cdn) {
		let row = locals[cdt][cdn];
		if (!row || !row.item_code) return;

		let val = flt(row.received_qty);
		if (val < 0) {
			val = 0;
			frappe.model.set_value(cdt, cdn, "received_qty", 0);
		}

		// Keep hidden confirmed_qty and qty in sync with received_qty
		row.confirmed_qty = val;
		row.qty = val;
		frappe.model.set_value(cdt, cdn, "confirmed_qty", val);
		frappe.model.set_value(cdt, cdn, "qty", val);
		frm.refresh_field("items");
	},

	confirmed_qty: function (frm, cdt, cdn) {
		let row = locals[cdt][cdn];
		if (!row) return;
		row.received_qty = flt(row.confirmed_qty);
		frappe.model.set_value(cdt, cdn, "received_qty", flt(row.confirmed_qty));
	},

	scanned_bin: function (frm, cdt, cdn) {
		let row = locals[cdt][cdn];
		if (!row.scanned_bin) {
			frappe.model.set_value(cdt, cdn, "location_scanned", 0);
			return;
		}

		let expected = row.target_warehouse || row.accepted_warehouse;
		let match = (row.accepted_warehouse && row.scanned_bin === row.accepted_warehouse) ||
			(row.target_warehouse && row.scanned_bin === row.target_warehouse);

		if (match) {
			let new_status = cint(row.item_scanned) ? "Putaway Verified" : "Location Scanned";
			frappe.model.set_value(cdt, cdn, {
				location_scanned: 1,
				verification_status: new_status,
			});

			let grid = frm.fields_dict.items?.grid;
			let grid_row = grid?.grid_rows_by_docname?.[cdn];
			if (grid_row) {
				grid_row.row.find("input[data-fieldname=\"location_scanned\"]").prop("checked", true);
				grid_row.row.find(".grid-static-col[data-fieldname=\"location_scanned\"] input[type=\"checkbox\"]")
					.prop("checked", true).addClass("disabled-selected").removeClass("disabled-deselected");
			}

			play_audio_beep(true);
			frappe.show_alert({
				message: __("✓ Scanned bin matches accepted warehouse! Location Scanned enabled."),
				indicator: "green",
			}, 4);
		} else {
			frappe.model.set_value(cdt, cdn, {
				location_scanned: 0,
				verification_status: "Location Mismatch",
			});

			let grid = frm.fields_dict.items?.grid;
			let grid_row = grid?.grid_rows_by_docname?.[cdn];
			if (grid_row) {
				grid_row.row.find("input[data-fieldname=\"location_scanned\"]").prop("checked", false);
				grid_row.row.find(".grid-static-col[data-fieldname=\"location_scanned\"] input[type=\"checkbox\"]")
					.prop("checked", false).removeClass("disabled-selected").addClass("disabled-deselected");
			}

			play_audio_beep(false);
			frappe.show_alert({
				message: __(
					"Scanned Location <b>{0}</b> does NOT match Accepted Warehouse (<b>{1}</b>).",
					[row.scanned_bin, row.accepted_warehouse || expected || "Not Set"]
				),
				indicator: "orange",
			}, 5);
		}
	},
});

function handle_barcode_scan_result(frm, res, raw_barcode) {
	let items = frm.doc.items || [];
	if (!items.length) {
		frappe.show_alert({
			message: __("Please select a Purchase Receipt first to load items."),
			indicator: "orange",
		}, 4);
		return;
	}

	if (res.type === "item") {
		// 1st Preference: matching item where item_scanned is not yet ticked
		// 2nd Preference: any matching item row where verification_status != "Putaway Verified"
		// 3rd Preference: any matching row for this item
		let matched_row =
			items.find(
				(r) =>
					r.item_code === res.item_code &&
					cint(r.item_scanned) === 0
			) ||
			items.find(
				(r) =>
					r.item_code === res.item_code &&
					r.verification_status !== "Putaway Verified"
			) ||
			items.find((r) => r.item_code === res.item_code);

		if (!matched_row) {
			frappe.show_alert(
				{
					message: __(
						"Item <b>{0}</b> is not in this Stock Confirmation.",
						[res.item_code]
					),
					indicator: "orange",
				},
				5
			);
			return;
		}

		// Keep the allocated received quantity as-is (do NOT increment qty on scan)
		let rec_qty = flt(matched_row.received_qty);
		let confirmed_qty_val = rec_qty > 0 ? rec_qty : (flt(matched_row.confirmed_qty) || 1);
		let new_status = cint(matched_row.location_scanned) ? "Putaway Verified" : "Item Scanned";

		// Update in-memory row properties immediately
		matched_row.item_scanned = 1;
		matched_row.received_qty = confirmed_qty_val;
		matched_row.confirmed_qty = confirmed_qty_val;
		matched_row.qty = confirmed_qty_val;
		matched_row.verification_status = new_status;
		frm.last_scanned_row_name = matched_row.name;

		if (res.serial_no) matched_row.serial_no = res.serial_no;
		if (res.batch_no && !matched_row.batch_no) matched_row.batch_no = res.batch_no;

		// Set values via model to trigger standard Frappe bindings and mark doc dirty
		frappe.model.set_value(matched_row.doctype, matched_row.name, {
			item_scanned: 1,
			received_qty: confirmed_qty_val,
			confirmed_qty: confirmed_qty_val,
			qty: confirmed_qty_val,
			verification_status: new_status,
			serial_no: matched_row.serial_no,
			batch_no: matched_row.batch_no,
		});

		// Directly update grid row DOM elements
		let grid = frm.fields_dict.items?.grid;
		let grid_row = grid?.grid_rows_by_docname?.[matched_row.name];
		if (grid_row) {
			grid_row.refresh_field("item_scanned");
			grid_row.refresh_field("received_qty");
			grid_row.refresh_field("confirmed_qty");
			grid_row.refresh_field("qty");
			grid_row.refresh_field("verification_status");

			// Ensure physical checkbox input element in row is checked
			grid_row.row.find("input[data-fieldname=\"item_scanned\"]").prop("checked", true);
			grid_row.row.find(".grid-static-col[data-fieldname=\"item_scanned\"] input[type=\"checkbox\"]").prop("checked", true).addClass("disabled-selected").removeClass("disabled-deselected");
		}

		grid?.refresh();
		frm.refresh_field("items");

		play_audio_beep(true);

		frappe.show_alert(
			{
				message: __(
					"✓ Item <b>{0}</b> verified! ({1} units). Accepted Warehouse: <b>{2}</b>",
					[
						matched_row.item_code,
						confirmed_qty_val,
						matched_row.accepted_warehouse || matched_row.target_warehouse || "Pending",
					]
				),
				indicator: "green",
			},
			5
		);
	} else if (res.type === "warehouse") {
		// Location bin scanned
		// 1st priority: Row where target_warehouse matches AND location_scanned is not yet checked
		let target_row = items.find(
			(r) =>
				(r.target_warehouse === res.warehouse || r.accepted_warehouse === res.warehouse) &&
				!cint(r.location_scanned)
		);

		// 2nd priority: If an item was just scanned, try to assign bin to that item row if warehouse not yet set
		if (!target_row && frm.last_scanned_row_name) {
			let last_row = items.find((r) => r.name === frm.last_scanned_row_name);
			if (last_row && !cint(last_row.location_scanned) && !last_row.accepted_warehouse && !last_row.target_warehouse) {
				target_row = last_row;
			}
		}

		// 3rd priority: If an item row matches the scanned warehouse even if location_scanned is already checked
		if (!target_row) {
			target_row = items.find(
				(r) =>
					r.target_warehouse === res.warehouse ||
					r.accepted_warehouse === res.warehouse
			);
		}

		// 4th priority: The row that was most recently item-scanned
		if (!target_row && frm.last_scanned_row_name) {
			let r = items.find((row) => row.name === frm.last_scanned_row_name);
			if (r && !cint(r.location_scanned)) {
				target_row = r;
			}
		}

		// 5th priority: Any row that has item_scanned = 1 but location not yet verified
		if (!target_row) {
			target_row = items.find(
				(r) => cint(r.item_scanned) && !cint(r.location_scanned)
			);
		}

		// 6th priority: Fall back to first row where location is not yet verified
		if (!target_row) {
			target_row = items.find((r) => !cint(r.location_scanned));
		}

		if (!target_row) {
			play_audio_beep(false);
			frappe.show_alert(
				{
					message: __(
						"All items in this Stock Confirmation have already been location-verified.",
						[res.warehouse]
					),
					indicator: "blue",
				},
				5
			);
			return;
		}

		let expected_wh = target_row.target_warehouse;
		let accepted_wh = target_row.accepted_warehouse;
		let is_match =
			(accepted_wh && res.warehouse === accepted_wh) ||
			(expected_wh && res.warehouse === expected_wh);

		// Auto-assign warehouse if not yet set
		if (!is_match && !accepted_wh && !expected_wh) {
			target_row.accepted_warehouse = res.warehouse;
			target_row.target_warehouse = res.warehouse;
			frappe.model.set_value(target_row.doctype, target_row.name, {
				accepted_warehouse: res.warehouse,
				target_warehouse: res.warehouse,
			});
			is_match = true;
		}

		let grid = frm.fields_dict.items?.grid;
		let grid_row = grid?.grid_rows_by_docname?.[target_row.name];

		if (is_match) {
			// MATCH: Enable Location Scanned checkbox
			let new_status = cint(target_row.item_scanned) ? "Putaway Verified" : "Location Scanned";

			target_row.scanned_bin = res.warehouse;
			target_row.location_scanned = 1;
			target_row.verification_status = new_status;

			frappe.model.set_value(target_row.doctype, target_row.name, {
				scanned_bin: res.warehouse,
				location_scanned: 1,
				verification_status: new_status,
			});

			if (grid_row) {
				grid_row.refresh_field("scanned_bin");
				grid_row.refresh_field("location_scanned");
				grid_row.refresh_field("verification_status");

				// Ensure physical checkbox input element in row is checked
				grid_row.row.find("input[data-fieldname=\"location_scanned\"]").prop("checked", true);
				grid_row.row.find(".grid-static-col[data-fieldname=\"location_scanned\"] input[type=\"checkbox\"]")
					.prop("checked", true).addClass("disabled-selected").removeClass("disabled-deselected");
			}

			grid?.refresh();
			frm.refresh_field("items");

			play_audio_beep(true);

			frappe.show_alert(
				{
					message: __(
						"✓ Bin <b>{0}</b> verified for <b>{1}</b>! Status: <b>{2}</b>",
						[res.warehouse, target_row.item_code, new_status]
					),
					indicator: "green",
				},
				5
			);
		} else {
			// MISMATCH: Location does NOT match accepted warehouse!
			let new_status = "Location Mismatch";

			target_row.scanned_bin = res.warehouse;
			target_row.location_scanned = 0;
			target_row.verification_status = new_status;

			frappe.model.set_value(target_row.doctype, target_row.name, {
				scanned_bin: res.warehouse,
				location_scanned: 0,
				verification_status: new_status,
			});

			if (grid_row) {
				grid_row.refresh_field("scanned_bin");
				grid_row.refresh_field("location_scanned");
				grid_row.refresh_field("verification_status");

				grid_row.row.find("input[data-fieldname=\"location_scanned\"]").prop("checked", false);
				grid_row.row.find(".grid-static-col[data-fieldname=\"location_scanned\"] input[type=\"checkbox\"]")
					.prop("checked", false).removeClass("disabled-selected").addClass("disabled-deselected");
			}

			grid?.refresh();
			frm.refresh_field("items");

			play_audio_beep(false);

			frappe.show_alert({
				message: __(
					"Scanned Location <b>{0}</b> does NOT match Accepted Warehouse (<b>{1}</b>) for Item <b>{2}</b>.",
					[
						res.warehouse,
						accepted_wh || expected_wh || "Not Set",
						target_row.item_code,
					]
				),
				indicator: "orange",
			}, 5);
		}
	}
}

function fetch_items_from_pr(frm) {
	if (!frm.doc.purchase_receipt) {
		frappe.show_alert({
			message: __("Please select a Purchase Receipt first."),
			indicator: "orange",
		}, 4);
		return;
	}

	frappe.call({
		method:
			"warehouse_management_integration.warehouse_management_integration.doctype.stock_confirmation.stock_confirmation.get_items_from_purchase_receipt",
		args: {
			purchase_receipt: frm.doc.purchase_receipt,
		},
		freeze: true,
		freeze_message: __("Fetching items from Purchase Receipt..."),
		callback: function (r) {
			if (r.message) {
				let data = r.message;
				if (data.supplier) {
					frm.set_value("supplier", data.supplier);
				}
				if (data.company) {
					frm.set_value("company", data.company);
				}

				frm.clear_table("items");

				if (data.items && data.items.length > 0) {
					data.items.forEach(function (item) {
						let row = frm.add_child("items");
						Object.assign(row, item);
					});
					frm.refresh_field("items");
					frappe.show_alert({
						message: __("{0} items loaded from {1}", [
							data.items.length,
							frm.doc.purchase_receipt,
						]),
						indicator: "green",
					});
				} else {
					frm.refresh_field("items");
					frappe.show_alert({
						message: __(
							"No items with positive received quantity were found in Purchase Receipt {0}.",
							[frm.doc.purchase_receipt]
						),
						indicator: "orange",
					}, 5);
				}
			}
		},
	});
}

let _sc_audio_ctx = null;

function get_audio_context() {
	try {
		if (!_sc_audio_ctx || _sc_audio_ctx.state === "closed") {
			let AudioCtx = window.AudioContext || window.webkitAudioContext;
			if (AudioCtx) {
				_sc_audio_ctx = new AudioCtx();
			}
		}
		if (_sc_audio_ctx && _sc_audio_ctx.state === "suspended") {
			_sc_audio_ctx.resume();
		}
	} catch (e) {
		console.warn("AudioContext init error:", e);
	}
	return _sc_audio_ctx;
}

function play_audio_beep(success = true) {
	try {
		let ctx = get_audio_context();
		if (!ctx) return;

		let now = ctx.currentTime;

		if (success) {
			// Pleasant 2-tone rising chime (880 Hz -> 1175 Hz): "Ding-Ding!"
			let osc = ctx.createOscillator();
			let gain = ctx.createGain();
			osc.type = "sine";
			osc.frequency.setValueAtTime(880, now);
			osc.frequency.setValueAtTime(1175, now + 0.08);

			gain.gain.setValueAtTime(0.25, now);
			gain.gain.exponentialRampToValueAtTime(0.001, now + 0.22);

			osc.connect(gain);
			gain.connect(ctx.destination);
			osc.start(now);
			osc.stop(now + 0.22);
		} else {
			// Distinct, loud industrial double-buzz: "BZZT - BZZT!"
			// Tone 1: 320 Hz sawtooth
			let osc1 = ctx.createOscillator();
			let gain1 = ctx.createGain();
			osc1.type = "sawtooth";
			osc1.frequency.setValueAtTime(320, now);
			gain1.gain.setValueAtTime(0.35, now);
			gain1.gain.exponentialRampToValueAtTime(0.001, now + 0.15);
			osc1.connect(gain1);
			gain1.connect(ctx.destination);
			osc1.start(now);
			osc1.stop(now + 0.15);

			// Tone 2: 240 Hz lower buzz
			let osc2 = ctx.createOscillator();
			let gain2 = ctx.createGain();
			osc2.type = "sawtooth";
			osc2.frequency.setValueAtTime(240, now + 0.18);
			gain2.gain.setValueAtTime(0.40, now + 0.18);
			gain2.gain.exponentialRampToValueAtTime(0.001, now + 0.38);
			osc2.connect(gain2);
			gain2.connect(ctx.destination);
			osc2.start(now + 0.18);
			osc2.stop(now + 0.38);
		}
	} catch (e) {
		console.warn("Audio feedback error:", e);
	}
}

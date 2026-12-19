(function () {
	const SELLING_DOCTYPES = ["Quotation", "Sales Order", "Sales Invoice"];
	const SELLING_CHILD_DOCTYPES = ["Quotation Item", "Sales Order Item", "Sales Invoice Item"];

	function apply_selling_warehouse_query(frm) {
		frm.set_query("warehouse", "items", function (doc, cdt, cdn) {
			const row =
				(locals[cdt] && locals[cdt][cdn]) ||
				(cdt && cdn ? frappe.get_doc(cdt, cdn) : null);
			return {
				query: "warehouse_management_integration.api.item.get_item_selling_warehouses_query",
				filters: {
					item_code: row ? row.item_code : "",
					company: (doc && doc.company) || frm.doc.company || undefined,
					set_warehouse: (doc && doc.set_warehouse) || frm.doc.set_warehouse || undefined,
					doctype: (doc && doc.doctype) || frm.doc.doctype || undefined,
				},
			};
		});
	}

	function schedule_selling_warehouse_query(frm) {
		apply_selling_warehouse_query(frm);
		if (frm._wmi_wh_timers) {
			frm._wmi_wh_timers.forEach((t) => clearTimeout(t));
		}
		// Re-apply after other apps' handlers (e.g. sabco uses setTimeout(..., 100) in SO/SI refresh)
		frm._wmi_wh_timers = [0, 150, 350].map((delay) =>
			setTimeout(() => apply_selling_warehouse_query(frm), delay)
		);
	}

	SELLING_DOCTYPES.forEach((doctype) => {
		frappe.ui.form.on(doctype, {
			setup(frm) {
				schedule_selling_warehouse_query(frm);
			},
			onload(frm) {
				schedule_selling_warehouse_query(frm);
			},
			refresh(frm) {
				schedule_selling_warehouse_query(frm);
			},
			company(frm) {
				schedule_selling_warehouse_query(frm);
			},
			set_warehouse(frm) {
				schedule_selling_warehouse_query(frm);
			},
			update_stock(frm) {
				schedule_selling_warehouse_query(frm);
			},
			is_pos(frm) {
				schedule_selling_warehouse_query(frm);
			},
		});
	});

	SELLING_CHILD_DOCTYPES.forEach((child_doctype) => {
		frappe.ui.form.on(child_doctype, {
			item_code(frm, cdt, cdn) {
				const row = locals[cdt] && locals[cdt][cdn];
				if (!row || !row.item_code) {
					return;
				}
				// Preserve explicitly mapped source warehouses unless blank
				const is_mapped = Boolean(
					row.sales_order || row.delivery_note || row.prevdoc_docname
				);
				if (is_mapped && row.warehouse) {
					return;
				}

				frappe.after_ajax(() => {
					const current_row = locals[cdt] && locals[cdt][cdn];
					if (!current_row || !current_row.item_code) {
						return;
					}
					const still_mapped = Boolean(
						current_row.sales_order ||
							current_row.delivery_note ||
							current_row.prevdoc_docname
					);
					if (still_mapped && current_row.warehouse) {
						return;
					}

					frappe.call({
						method: "warehouse_management_integration.api.item.get_item_selling_storage_warehouse",
						args: {
							item_code: current_row.item_code,
							company: frm.doc.company,
							set_warehouse: frm.doc.set_warehouse || undefined,
							reference_doctype: frm.doc.doctype || undefined,
						},
						callback(r) {
							if (r && r.message && current_row.warehouse !== r.message) {
								frappe.model.set_value(cdt, cdn, "warehouse", r.message);
							}
						},
					});
				});
			},
		});
	});
})();

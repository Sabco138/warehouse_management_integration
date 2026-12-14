(function () {
	const SELLING_DOCTYPES = ["Quotation", "Sales Order", "Sales Invoice"];
	const SELLING_CHILD_DOCTYPES = ["Quotation Item", "Sales Order Item", "Sales Invoice Item"];

	function apply_selling_warehouse_query(frm) {
		frm.set_query("warehouse", "items", function (doc, cdt, cdn) {
			const row = locals[cdt] && locals[cdt][cdn];
			return {
				query: "warehouse_management_integration.api.item.get_item_selling_warehouses_query",
				filters: {
					item_code: row ? row.item_code : null,
					company: doc ? doc.company : null,
				},
			};
		});
	}

	SELLING_DOCTYPES.forEach((doctype) => {
		frappe.ui.form.on(doctype, {
			setup(frm) {
				apply_selling_warehouse_query(frm);
			},
			onload(frm) {
				apply_selling_warehouse_query(frm);
			},
			refresh(frm) {
				apply_selling_warehouse_query(frm);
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
				const is_mapped = Boolean(row.sales_order || row.delivery_note || row.prevdoc_docname);
				if (is_mapped && row.warehouse) {
					return;
				}

				frappe.after_ajax(() => {
					const current_row = locals[cdt] && locals[cdt][cdn];
					if (!current_row || !current_row.item_code) {
						return;
					}
					frappe.call({
						method: "warehouse_management_integration.api.item.get_item_selling_storage_warehouse",
						args: {
							item_code: current_row.item_code,
							company: frm.doc.company,
						},
						callback(r) {
							if (r.message) {
								frappe.model.set_value(cdt, cdn, "warehouse", r.message);
							}
						},
					});
				});
			},
		});
	});
})();

<template>
	<v-row justify="center">
		<!-- scrollable: only the card text scrolls, so the search and buttons stay in view -->
		<v-dialog v-model="draftsDialog" max-width="900px" scrollable>
			<v-card>
				<v-card-title>
					<span class="text-h5 text-primary">{{ __("Select Sales Orders") }}</span>
				</v-card-title>
				<div class="px-4 pb-3">
					<v-text-field
						color="primary"
						:label="frappe._('Search by Order ID or Customer')"
						prepend-inner-icon="mdi-magnify"
						hide-details
						autofocus
						v-model="order_name"
						@keydown.enter="search_now"
						density="compact"
						clearable
						class="pos-themed-input"
					></v-text-field>
					<div v-if="selected.length" class="picked-orders mt-2">
						<v-chip
							v-for="name in selected"
							:key="name"
							size="small"
							color="primary"
							class="mr-1 mb-1"
							closable
							@click:close="unpick(name)"
							>{{ name }}</v-chip
						>
					</div>
				</div>
				<v-card-text class="pa-1">
					<!-- virtual: draws only the rows on screen, so "All" stays fast -->
					<v-data-table-virtual
						:headers="headers"
						:items="dialog_data"
						:custom-key-sort="keep_server_order"
						:loading="loading"
						ref="orders_table"
						v-model:sort-by="sort_by"
						item-value="name"
						class="elevation-1"
						height="45vh"
						fixed-header
						show-select
						:model-value="selected"
						@update:model-value="on_select"
						select-strategy="page"
						:no-data-text="__('No sales orders found')"
					>
						<!-- No "select all": orders of one customer only -->
						<template v-slot:header.data-table-select></template>
						<template v-slot:item.grand_total="{ item }">
							{{ currencySymbol(item.currency) }}
							{{ formatCurrency(item.grand_total) }}
						</template>
					</v-data-table-virtual>
				</v-card-text>
				<v-divider></v-divider>
				<v-card-actions class="flex-wrap">
					<v-select
						:label="frappe._('Rows')"
						v-model="page_length"
						:items="page_length_options"
						:disabled="loading"
						density="compact"
						hide-details
						class="rows-select pos-themed-input"
						@update:model-value="go_to_page(1)"
					></v-select>
					<span v-if="!page_length" class="text-body-2 mx-2"
						>{{ dialog_data.length }} {{ __("orders") }}</span
					>
					<template v-else>
						<v-btn
							icon="mdi-chevron-left"
							size="small"
							:aria-label="__('Previous')"
							:disabled="loading || page === 1"
							@click="go_to_page(page - 1)"
						></v-btn>
						<span class="text-body-2">{{ __("Page") }} {{ page }}</span>
						<v-btn
							icon="mdi-chevron-right"
							size="small"
							:aria-label="__('Next')"
							:disabled="loading || !has_more"
							@click="go_to_page(page + 1)"
						></v-btn>
					</template>
					<v-spacer></v-spacer>
					<v-btn color="error" theme="dark" @click="close_dialog">{{ __("Close") }}</v-btn>
					<v-btn
						color="success"
						theme="dark"
						:disabled="!selected.length"
						:loading="submitting"
						@click="submit_dialog"
						>{{ __("Select") }}{{ selected.length ? ` (${selected.length})` : "" }}</v-btn
					>
				</v-card-actions>
			</v-card>
		</v-dialog>
	</v-row>
</template>

<script>
/* global frappe, __ */
import { markRaw } from "vue";
import format from "../../format";
export default {
	// props: ["draftsDialog"],
	mixins: [format],
	data: () => ({
		draftsDialog: false,
		pos_profile: {},
		selected: [], // IDs of the ticked orders
		picked: {}, // The ticked orders by ID, also when they are not in the list now
		open_id: 0,
		dialog_data: [],
		order_name: "",
		page: 1,
		page_length: 50, // 0 means all
		page_length_options: [
			...[10, 25, 50, 100].map((rows) => ({ title: String(rows), value: rows })),
			{ title: __("All"), value: 0 },
		],
		// The server already sorted the rows; a tie leaves them as they are
		keep_server_order: { customer_name: () => 0, transaction_date: () => 0, name: () => 0 },
		has_more: false,
		sort_by: [],
		loading: false,
		load_request: 0,
		loaded_search: null, // Search text of the list on screen
		search_timer: null,
		submitting: false,
		headers: [
			{
				title: __("Customer"),
				key: "customer_name",
				align: "start",
				sortable: true,
			},
			{
				title: __("Date"),
				align: "start",
				sortable: true,
				key: "transaction_date",
			},
			//   {
			//     title: __("Time"),
			//     align: "start",
			//     sortable: true,
			//     key: "posting_time",
			//   },
			{
				title: __("Order"),
				key: "name",
				align: "start",
				sortable: true,
			},
			{
				title: __("Amount"),
				key: "grand_total",
				align: "end",
				sortable: false,
			},
		],
	}),
	watch: {
		order_name() {
			this.search_later();
		},
		sort_by() {
			if (this.draftsDialog) this.go_to_page(1);
		},
	},
	methods: {
		close_dialog() {
			this.draftsDialog = false;
		},

		clearSelected() {
			this.selected = [];
			this.picked = {};
		},

		// Wait for a pause in typing before asking the server
		search_later() {
			clearTimeout(this.search_timer);
			this.search_timer = setTimeout(() => this.search_now(), 300);
		},

		search_now() {
			clearTimeout(this.search_timer);
			// Nothing new to look for, e.g. the box was emptied when the popup opened
			if (!this.draftsDialog || this.search_text() === this.loaded_search) return;
			this.go_to_page(1);
		},

		search_text() {
			return (this.order_name || "").trim();
		},

		go_to_page(page) {
			this.page = page;
			this.load_orders();
		},

		async load_orders() {
			const request = ++this.load_request;
			const [sort] = this.sort_by;
			this.loading = true;
			this.loaded_search = this.search_text();
			try {
				const r = await frappe.call({
					method: "posawesome.posawesome.api.sales_orders.search_orders",
					args: {
						company: this.pos_profile.company,
						currency: this.pos_profile.currency,
						order_name: this.loaded_search,
						start: (this.page - 1) * this.page_length,
						page_length: this.page_length,
						sort_by: sort?.key || "",
						sort_desc: sort?.order === "desc" ? 1 : 0,
					},
				});
				// Ignore a slow answer if a newer search or page was asked for
				if (request === this.load_request) {
					// markRaw: the rows never change, so don't make thousands of them reactive
					this.dialog_data = markRaw(r.message?.orders || []);
					this.has_more = Boolean(r.message?.has_more);
					const list = this.$refs.orders_table?.$el?.querySelector(".v-table__wrapper");
					if (list) list.scrollTop = 0;
				}
			} catch (error) {
				console.error("Failed to load sales orders", error);
				if (request === this.load_request) {
					// Don't show old orders under a new search
					this.dialog_data = [];
					this.has_more = false;
					this.loaded_search = null;
				}
			} finally {
				if (request === this.load_request) {
					this.loading = false;
				}
			}
		},

		// Ticks are kept by order ID, so they stay when the search or page changes
		async on_select(names) {
			const rows = new Map(this.dialog_data.map((order) => [order.name, order]));
			const picked = names.map((name) => this.picked[name] || rows.get(name)).filter(Boolean);
			const customer = Object.values(this.picked)[0]?.customer ?? picked[0]?.customer;
			const allowed = picked.filter((order) => order.customer === customer);

			this.selected = names;
			this.picked = Object.fromEntries(allowed.map((order) => [order.name, order]));
			if (allowed.length !== names.length) {
				this.eventBus.emit("show_message", {
					title: __("Please select orders of one customer only"),
					color: "warning",
				});
				// Let the table show the tick first, or it would not notice it was removed
				await this.$nextTick();
				this.selected = Object.keys(this.picked);
			}
		},

		unpick(name) {
			this.on_select(this.selected.filter((selected) => selected !== name));
		},

		async submit_dialog() {
			if (!this.selected.length || this.submitting) return;
			this.submitting = true;
			const open_id = this.open_id;
			const names = [...this.selected];
			let temp_invoice = null;
			try {
				// The list has only summary fields, so get the full orders now
				const responses = await Promise.all(
					names.map((order_name) =>
						frappe.call({
							method: "posawesome.posawesome.api.sales_orders.get_order",
							args: { order_name },
						}),
					),
				);
				const orders = responses.map((r) => r.message);

				// A temporary invoice tells us what is still left to bill
				const invoice_res = await frappe.call({
					method: "posawesome.posawesome.api.invoices.create_sales_invoice_from_order",
					args: { sales_order: names },
				});
				temp_invoice = invoice_res.message;

				// The cashier closed (or reopened) the popup while waiting
				if (!this.draftsDialog || open_id !== this.open_id) return;

				this.eventBus.emit("load_order", this.merge_orders(orders, temp_invoice));
				this.draftsDialog = false;
			} catch (error) {
				console.error("Failed to load sales order", error);
			} finally {
				this.submitting = false;
				if (temp_invoice?.name) {
					frappe.call({
						method: "posawesome.posawesome.api.invoices.delete_sales_invoice",
						args: { sales_invoice: temp_invoice.name },
					});
				}
			}
		},

		// Put the items of all picked orders in one cart
		merge_orders(orders, invoice) {
			const billable = new Map((invoice?.items || []).map((item) => [item.so_detail, item]));
			const row_ids = new Set();
			const items = orders
				.flatMap((order) => order.items)
				// Items that are not on the invoice have nothing left to bill
				.filter((item) => billable.has(item.name))
				.map((item) => {
					const { qty, amount, uom, rate } = billable.get(item.name);
					// Copied orders can share row ids; the cart needs a different one per row
					const posa_row_id = row_ids.has(item.posa_row_id) ? "" : item.posa_row_id;
					if (posa_row_id) row_ids.add(posa_row_id);
					return {
						...item,
						qty,
						amount,
						uom,
						rate,
						posa_row_id,
						sales_order: item.parent,
						so_detail: item.name,
					};
				});
			return {
				...orders[0],
				items,
				posa_offers: orders.flatMap((order) => order.posa_offers || []),
				posa_sales_orders: orders.map((order) => order.name),
			};
		},
	},
	created: function () {
		this.eventBus.on("open_orders", (data) => {
			if (data?.pos_profile) this.pos_profile = data.pos_profile;
			this.clearSelected();
			this.dialog_data = [];
			this.has_more = false;
			this.order_name = "";
			// Opening loads the list anyway, so only reset the sort when there is one
			if (this.sort_by.length) this.sort_by = [];
			this.open_id += 1;
			this.draftsDialog = true;
			this.go_to_page(1);
		});
	},
	mounted() {
		this.eventBus.on("register_pos_profile", (data) => {
			this.pos_profile = data.pos_profile;
		});
	},
	beforeUnmount() {
		clearTimeout(this.search_timer);
		this.eventBus.off("open_orders");
		this.eventBus.off("register_pos_profile");
	},
};
</script>

<style scoped>
.picked-orders {
	max-height: 64px;
	overflow-y: auto;
}
.rows-select {
	flex: 0 0 110px;
}
</style>

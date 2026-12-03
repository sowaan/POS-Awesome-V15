<template>
	<v-row align="center" class="items px-3 py-2 mt-0" v-if="pos_profile.posa_use_delivery_charges">
		<v-col cols="12" sm="8" class="pb-0 mb-0 pr-0 pt-0">
			<v-autocomplete
				density="compact"
				clearable
				auto-select-first
				variant="solo"
				color="primary"
				:label="frappe._('Delivery Charges')"
				v-model="internal_selected_delivery_charge"
				:items="delivery_charges"
				item-title="name"
				item-value="name"
				return-object
				class="pos-themed-input sleek-field"
				:no-data-text="__('Charges not found')"
				hide-details
				:customFilter="deliveryChargesFilter"
				:disabled="readonly"
				@update:model-value="onUpdate"
			>
				<template v-slot:item="{ props, item }">
					<v-list-item v-bind="props">
						<v-list-item-title
							class="text-primary text-subtitle-1"
							v-html="item.raw.name"
						></v-list-item-title>
						<v-list-item-subtitle v-html="`Rate: ${item.raw.rate}`"></v-list-item-subtitle>
					</v-list-item>
				</template>
			</v-autocomplete>
		</v-col>
		<v-col cols="12" sm="4" class="pb-0 mb-0 pt-0">
			<v-text-field
				density="compact"
				variant="solo"
				color="primary"
				:label="frappe._('Delivery Charges Rate')"
				class="pos-themed-input sleek-field"
				hide-details
				inputmode="decimal"
				:model-value="rateFocused ? rateText : formatCurrency(delivery_charges_rate)"
				:prefix="currencySymbol()"
				:disabled="readonly || !selected_delivery_charge"
				@update:model-value="onRateInput"
				@focus="onRateFocus"
				@blur="rateFocused = false"
				@keydown.enter="$event.target.blur()"
			></v-text-field>
		</v-col>
	</v-row>
</template>

<script>
import { formatUtils } from "../../format.js";

export default {
	emits: ["update:selected_delivery_charge", "update:delivery_charges_rate"],
	props: {
		pos_profile: Object,
		delivery_charges: Array,
		selected_delivery_charge: [Object, String],
		delivery_charges_rate: Number,
		deliveryChargesFilter: Function,
		formatCurrency: Function,
		currencySymbol: Function,
		readonly: Boolean,
	},
	data() {
		return {
			internal_selected_delivery_charge: this.selected_delivery_charge,
			rateFocused: false,
			rateText: "", // Raw text while the cashier is typing
		};
	},
	computed: {},
	watch: {
		selected_delivery_charge(val) {
			this.internal_selected_delivery_charge = val;
		},
	},
	methods: {
		onUpdate(val) {
			this.$emit("update:selected_delivery_charge", val);
		},
		onRateFocus(event) {
			this.rateText = String(this.delivery_charges_rate || 0);
			this.rateFocused = true;
			const input = event.target;
			this.$nextTick(() => input?.select?.());
		},
		// Update on every key so the total is right even if Pay is opened by shortcut
		onRateInput(val) {
			this.rateText = val ?? "";
			const text = formatUtils.fromArabicNumerals(String(this.rateText)).replace(/,/g, "");
			const rate = parseFloat(text);
			this.$emit("update:delivery_charges_rate", rate > 0 ? rate : 0);
		},
	},
};
</script>

<style scoped></style>

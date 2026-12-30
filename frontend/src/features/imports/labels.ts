import type { Schemas } from "@/services/api";

type Tone = "good" | "warn" | "bad" | "plain";
export const SHIPMENT: Record<Schemas["ShipmentRow"]["status"], [string, Tone]> = {
  planned: ["Planned", "plain"],
  in_transit: ["On the way", "warn"],
  arrived: ["Arrived", "warn"],
  cleared: ["Cleared by customs", "good"],
  delivered: ["Delivered", "good"],
  closed: ["Settled", "plain"],
  cancelled: ["Cancelled", "bad"],
};
export const MODES: Record<Schemas["ShipmentIn"]["mode"], string> = {
  sea: "Sea",
  air: "Air",
  road: "Road",
  rail: "Rail",
  courier: "Courier",
  local: "Local delivery",
};
export const MILESTONES: Record<Schemas["EventIn"]["kind"], string> = {
  booked: "Booked",
  departed: "Left",
  transhipped: "Changed ship or vehicle",
  delayed: "Delayed",
  arrived: "Arrived",
  customs_entry: "Customs entry made",
  customs_query: "Customs asked a question",
  customs_released: "Released by customs",
  delivered: "Delivered to us",
  note: "Note",
};
export const CUSTOMS: Record<string, string> = {
  none: "Not started",
  entered: "Entry made",
  queried: "Question open",
  released: "Released",
};
export const COSTS: Record<Schemas["CostIn"]["kind"], string> = {
  origin_handling: "Handling at origin",
  freight: "Freight",
  insurance: "Insurance",
  duty: "Import duty",
  levy: "Levies",
  vat: "Tax (VAT)",
  clearance: "Clearing agent",
  port_charges: "Port charges",
  local_transport: "Local transport",
  bank_fees: "Bank and exchange fees",
  inspection: "Inspection",
  other: "Other",
};
export const ALLOCATION: Record<Schemas["CostIn"]["allocation"], string> = {
  value: "By value",
  quantity: "By quantity",
  weight: "By weight",
  volume: "By volume",
};
/** What is missing before a landed cost can be submitted, and what to do about it. */
export const BLOCKERS: Record<string, string> = {
  no_goods: "Add the goods of this shipment.",
  not_delivered: "The shipment is not delivered yet.",
  not_received: "Some goods were not counted yet. Receive them on their order and choose this shipment.",
  exchange_rate_missing: "No exchange rate for the currency of an order. Enter one in the catalogue or below.",
  estimates_open: "Some costs are still estimates. Enter the real cost, or void the estimate.",
  order_being_changed: "An order in this shipment is being changed and needs approval.",
  cannot_allocate:
    "A cost is divided by weight or volume, but some goods have none. Charges are not in the figures below.",
};

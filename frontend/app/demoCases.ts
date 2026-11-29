import type { TransactionInput } from "./types";

export interface DemoCase {
  id: string;
  label: string;
  description: string;
  transaction: TransactionInput;
}

export const DEMO_CASES: DemoCase[] = [
  {
    id: "clear-fraud",
    label: "Case A — Clear Fraud",
    description:
      "New device, 2-day-old account, IP/billing mismatch, velocity spike, high amount, no purchase history for the Investigator to find that would contradict the hypothesis.",
    transaction: {
      transaction_id: "TXN_DEMO_A",
      customer_id: "CUST_DEMO_A",
      amount_inr: 78900,
      payment_method: "card",
      hour_of_day: 3,
      velocity_1h: 4,
      velocity_24h: 7,
      new_device: true,
      geo_mismatch: true,
      billing_shipping_mismatch: true,
      failed_attempts_prior: 3,
      account_age_days: 2,
      prior_successful_txns: 0,
      prior_chargebacks: 0,
      known_device_count: 1,
    },
  },
  {
    id: "ambiguous",
    label: "Case B — Ambiguous / Suspicious",
    description:
      "Late-night payment from a new device on an established account with no prior chargebacks.",
    transaction: {
      transaction_id: "TXN_DEMO_B",
      customer_id: "CUST_DEMO_B",
      amount_inr: 32400,
      payment_method: "card",
      hour_of_day: 2,
      velocity_1h: 2,
      velocity_24h: 4,
      new_device: true,
      geo_mismatch: false,
      billing_shipping_mismatch: false,
      failed_attempts_prior: 1,
      account_age_days: 640,
      prior_successful_txns: 34,
      prior_chargebacks: 0,
      known_device_count: 2,
    },
  },
  {
    id: "legitimate",
    label: "Case C — Legitimate",
    description:
      "Normal transaction amount and timing, established account, no mismatch signals. The historical fixture lacks a timestamp, so cross-event amount history is unavailable.",
    transaction: {
      transaction_id: "TXN_DEMO_C",
      customer_id: "CUST_DEMO_C",
      amount_inr: 2200,
      payment_method: "upi",
      hour_of_day: 11,
      velocity_1h: 0,
      velocity_24h: 1,
      new_device: false,
      geo_mismatch: false,
      billing_shipping_mismatch: false,
      failed_attempts_prior: 0,
      account_age_days: 410,
      prior_successful_txns: 22,
      prior_chargebacks: 0,
      known_device_count: 2,
    },
  },
];

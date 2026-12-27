import type { FileKind } from "@/components/attachments/attach";

export type OrderStatus = "new" | "accepted" | "delivered" | "cancelled" | "ignored";
export type OrderRow = {
  id: string; source: "whatsapp" | "pasted"; sender_name: string | null; phone: string | null; customer_id: string | null; status: OrderStatus;
  read_state: "waiting" | "reading" | "done" | "failed"; address: string | null; wanted_at: string | null; notes: string | null; sale_id: string | null;
  last_message_at: string; created_at: string; customer: string | null; customer_ar: string | null; items: number; unsure: number; total: number | null; last_text: string | null;
  /** WhatsApp lets the shop write back until then. Null when this customer hasn't written in 24 hours. */
  answer_until: string | null;
  /** The customer's last message has had no answer. */
  waiting: boolean;
  /** The other order that holds the customer's last message, when it isn't this one. */
  wrote_in: string | null;
};
type OrderLine = {
  id: string; said: string; product_id: string | null; quantity: number; unit_price: number | null; sure: boolean;
  name: string | null; name_ar: string | null; size: string | null; price: number | null;
};
export type OrderMessage = { id: string; direction: "in" | "out"; kind: string; body: string | null; file_name: string | null; file_kind: FileKind | null; has_file: boolean | null; sent_at: string;
  /** What became of an answer after Meta accepted it. Null on what customers send, and on answers from before this was recorded. */
  delivery: "accepted" | "sent" | "delivered" | "read" | "failed" | null; problem: { en: string; ar: string } | null };
export type Order = OrderRow & { lines: OrderLine[]; messages: OrderMessage[]; can_answer: boolean;
  /** Set when the shop would be writing first: the approved wording, with {{2}} where its own words go. */
  first: { ar: string; en: string } | null };

export const ORDER_STATUSES: { v: OrderStatus; en: string; ar: string; tone: "terra" | "sky" | "olive" | "neutral" }[] = [
  { v: "new", en: "New", ar: "جديد", tone: "terra" },
  { v: "accepted", en: "Accepted", ar: "مقبول", tone: "sky" },
  { v: "delivered", en: "Delivered", ar: "توصّل", tone: "olive" },
  { v: "cancelled", en: "Cancelled", ar: "ملغي", tone: "neutral" },
  { v: "ignored", en: "Not an order", ar: "مش طلب", tone: "neutral" },
];
type InMyLanguage = (en?: string | null, ar?: string | null) => string;
export const senderName = (o: OrderRow, inMyLanguage: InMyLanguage) =>
  o.customer && (!o.sender_name || o.sender_name === o.customer || o.sender_name === o.customer_ar) ? inMyLanguage(o.customer, o.customer_ar) : o.sender_name || "";
/** An answer sent in the last two minutes that hasn't reached the customer yet: worth asking about often. */
export const isOnItsWay = (o: Order | undefined | null) =>
  !!o?.messages.some((m) => (m.delivery === "accepted" || m.delivery === "sent") && Date.now() - new Date(m.sent_at).getTime() < 120_000);
export const isReading = (o: { read_state: string } | undefined | null) => o?.read_state === "waiting" || o?.read_state === "reading";

import { useQuery } from "@tanstack/react-query";
import api from "./client";

export interface AttachmentOut {
  id: string;
  transaction_id: string | null;
  original_filename: string | null;
  content_type: string;
  size_bytes: number;
  created_at: string;
}

/** Fields read from the receipt. Null means it could not be read; each
 * confidence runs from 0 (not found) to 1. */
export interface ReceiptSuggestion {
  amount: string | number | null;
  amount_confidence: number;
  date: string | null;
  date_confidence: number;
  merchant: string | null;
  merchant_confidence: number;
  raw_text: string;
  ocr_available: boolean;
}

export interface ReceiptScan {
  attachment: AttachmentOut;
  suggestion: ReceiptSuggestion;
}

export type ConfidenceLevel = "high" | "medium" | "low" | "none";

export function confidenceLevel(confidence: number): ConfidenceLevel {
  if (confidence >= 0.8) return "high";
  if (confidence >= 0.5) return "medium";
  if (confidence > 0) return "low";
  return "none";
}

interface PrefillableForm {
  date: string;
  description: string;
  amount: string;
  type: string;
}

/** Copy whatever the scan could read into a transaction form. Fields the
 * receipt did not yield keep the form's current values. */
export function applyReceiptSuggestion<T extends PrefillableForm>(form: T, suggestion: ReceiptSuggestion): T {
  const amount = suggestion.amount === null ? NaN : Number(suggestion.amount);
  return {
    ...form,
    type: "expense",
    ...(Number.isFinite(amount) && amount > 0 ? { amount: amount.toFixed(2) } : {}),
    ...(suggestion.date ? { date: suggestion.date } : {}),
    ...(suggestion.merchant ? { description: suggestion.merchant } : {}),
  };
}

/** The server's explanation for a rejected upload, when it gave one. */
export function receiptErrorMessage(err: unknown, fallback: string): string {
  const response = (err as { response?: { status?: number; data?: { detail?: unknown } } }).response;
  if (typeof response?.data?.detail === "string") return response.data.detail;
  if (response?.status === 413) return "That photo is too large to upload.";
  if (response?.status === 429) return "Too many scans in a short time. Try again in a minute.";
  return fallback;
}

export async function scanReceipt(file: File): Promise<ReceiptScan> {
  const body = new FormData();
  body.append("file", file);
  // OCR runs on the home server and can take a while on a large photo.
  const response = await api.post<ReceiptScan>("/receipts/scan", body, {
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 90_000,
  });
  return response.data;
}

export async function attachReceipt(attachmentId: string, transactionId: string): Promise<AttachmentOut> {
  const response = await api.put<AttachmentOut>(`/receipts/${attachmentId}/transaction`, {
    transaction_id: transactionId,
  });
  return response.data;
}

export async function deleteReceipt(attachmentId: string): Promise<void> {
  await api.delete<void>(`/receipts/${attachmentId}`);
}

function blobToDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as string);
    reader.onerror = () => reject(reader.error ?? new Error("Could not read image"));
    reader.readAsDataURL(blob);
  });
}

/** The receipt image as a data: URL. It is fetched through the API client so
 * the request carries the access token (an <img src> pointing at the API
 * could not), and data: is already allowed by the app's img-src policy. */
export function useReceiptImage(attachmentId: string | null | undefined) {
  return useQuery<string>({
    queryKey: ["receipts", "image", attachmentId],
    queryFn: async () => {
      const response = await api.get<Blob>(`/receipts/${attachmentId}/image`, { responseType: "blob" });
      return blobToDataUrl(response.data);
    },
    enabled: !!attachmentId,
    staleTime: Infinity,
    retry: 1,
  });
}

/** Which of the listed transactions have a receipt: transaction id -> receipt ids. */
export function useReceiptLookup(transactionIds: string[]) {
  return useQuery<Record<string, string[]>>({
    queryKey: ["receipts", "lookup", transactionIds],
    queryFn: () =>
      api
        .post<{ receipts: Record<string, string[]> }>("/receipts/lookup", { transaction_ids: transactionIds })
        .then((r) => r.data.receipts),
    enabled: transactionIds.length > 0,
    placeholderData: (previous) => previous,
  });
}

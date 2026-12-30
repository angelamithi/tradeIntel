export interface FieldError {
  field: string;
  message: string;
}

/** A failed API call. `code` is stable and safe to branch on; `message` is written for people. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly correlationId = "",
    readonly fields: FieldError[] = [],
    /** The whole answer, for details that belong to one error code. */
    readonly extra: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export function toApiError(status: number, body: unknown): ApiError {
  const b = (typeof body === "object" && body !== null ? body : {}) as Record<string, unknown>;
  const text = (v: unknown, fallback: string) => (typeof v === "string" ? v : fallback);
  return new ApiError(
    status,
    text(b.code, "unknown"),
    text(b.detail, "Something went wrong. Try again."),
    text(b.correlation_id, ""),
    Array.isArray(b.errors) ? (b.errors as FieldError[]) : [],
    b,
  );
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof TypeError) return "You appear to be offline. Check your connection and try again.";
  return "Something went wrong. Try again.";
}

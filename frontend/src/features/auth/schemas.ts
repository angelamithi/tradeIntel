import { z } from "zod";

export const email = z.email("Enter an email address");
export const newPassword = z.string().min(12, "Use at least 12 characters").max(128, "Use at most 128 characters");
export const PASSWORD_HINT = "At least 12 characters. A few unrelated words work well.";
export const required = (message: string) => z.string().trim().min(1, message);

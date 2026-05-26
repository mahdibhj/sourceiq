"use server";

import { ApiError, apiFetch } from "@/lib/api/client";
import type { CurrentUser } from "@/types/account";

export type ActionResult<T> = { ok: true; data: T } | { ok: false; error: string };

function toError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

// GET /api/v1/accounts/profile/me/ — the "who am I" endpoint
// (backend/apps/accounts/views.py's ProfileMeView) already existed for the
// profile page; it's used here just to read `is_superuser` off the nested `user` object.
export async function getCurrentUser(): Promise<ActionResult<CurrentUser>> {
  try {
    const profile = await apiFetch<{ user: CurrentUser }>("/api/v1/accounts/profile/me/");
    return { ok: true, data: profile.user };
  } catch (error) {
    return { ok: false, error: toError(error, "Failed to load the current user.") };
  }
}

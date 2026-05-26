// The frontend's consumer of GET /api/v1/accounts/profile/me/ — used to gate
// Agents Studio's "Legacy" status option to a superuser. Only the fields
// that endpoint's UserSummarySerializer actually returns are modeled here;
// ProfileSerializer's other top-level fields (avatar, phone, job_title,
// preferences) aren't needed by this first consumer, so they're left out
// rather than speculatively typed.
export type CurrentUser = {
  id: number;
  username: string;
  email: string;
  first_name: string;
  last_name: string;
  is_superuser: boolean;
};

import { leaveDashboard } from "./http";

/** Where a tab saves who is signed in. Other tabs see it change and stop showing the old user. */
export const SIGNED_IN_AS_KEY = "mailSherlockSignedInAs";

/** Throws if the server didn't confirm, so the page never claims something that didn't happen. */
async function endSession(path: string, method: string): Promise<void> {
  const res = await fetch(path, { method });
  if (!res.ok) throw new Error(`Server error ${res.status}`);
  localStorage.removeItem(SIGNED_IN_AS_KEY);
  leaveDashboard();
}

export const signOut = () => endSession("/auth/logout", "POST");
export const deleteMyData = () => endSession("/auth/account", "DELETE");

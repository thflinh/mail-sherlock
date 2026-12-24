/** Loads the landing page anew, which drops the user's data from memory and stops any reply still streaming. */
export function leaveDashboard(): void {
  window.location.replace("/");
}

/** fetch() for signed-in requests. A 401 means the session is over: it expired, or it ended in another tab. */
export async function apiFetch(path: string, init?: RequestInit): Promise<Response> {
  const res = await fetch(path, init);
  if (res.status === 401) leaveDashboard();
  return res;
}

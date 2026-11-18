// The signed-in user and the session token the API issued at login.
//
// The token is an opaque random string (not the Horilla tokens, which never leave the
// backend). It's kept in localStorage so a reload stays signed in; the API ends idle
// sessions on its own, and Sign out ends it immediately.

export type User = {
  username: string;
  name: string;
  employee_id: number | null;
  role: string; // Horilla's role: hrexec, manager or employee
  is_admin: boolean; // may change Settings
};

const KEY = "hr-assistant:session";

export function getToken(): string | null {
  try {
    return localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

export function setToken(token: string) {
  try {
    localStorage.setItem(KEY, token);
  } catch {
    // storage unavailable: the user will need to sign in again after a reload
  }
}

export function clearToken() {
  try {
    localStorage.removeItem(KEY);
  } catch {
    // nothing stored
  }
}

/** Thrown by API calls when the session is missing or has ended. */
export class UnauthorizedError extends Error {
  constructor(message = "Your session has ended. Sign in again.") {
    super(message);
    this.name = "UnauthorizedError";
  }
}

const ROLE_LABELS: Record<string, string> = {
  hrexec: "HR",
  manager: "Manager",
  employee: "Employee",
};

/** How the header describes the user, e.g. "Admin" or "Manager". */
export function roleLabel(user: Pick<User, "role" | "is_admin">): string {
  if (user.is_admin) return "Admin";
  return ROLE_LABELS[user.role] ?? user.role;
}

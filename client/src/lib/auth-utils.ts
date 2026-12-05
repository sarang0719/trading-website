export function isUnauthorizedError(error: Error): boolean {
  return /^401: .*Unauthorized/.test(error.message);
}

// Refresh active workspace session transparently without a login screen
export function redirectToLogin(_toast?: (options: { title: string; description: string; variant: string }) => void) {
  fetch("/api/user?autoGuest=1", { credentials: "include" }).catch(() => {});
}

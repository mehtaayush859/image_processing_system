/** Sign-in wording that depends on who may sign up (`GET /v1/auth/config`). */

/** What the sign-in form says before the visitor enters an address. */
export function signInDescription(inviteOnly: boolean): string {
  return inviteOnly
    ? "SightGuard is invite-only for now. Enter your email: invited addresses get a one-time sign-in link, and anyone else can request access."
    : "We'll email you a sign-in link. No password needed; new here? The link creates your account.";
}

/** What the form says once a request was sent. Never reveals whether the address has an account. */
export function sentDescription(inviteOnly: boolean): string {
  return inviteOnly
    ? "If it has an account or an invite, a sign-in link is on its way (it works once, for 15 minutes). If not, we've emailed you to say your request for access is noted."
    : "If it can sign in, a link is on its way. It works once and expires in 15 minutes.";
}

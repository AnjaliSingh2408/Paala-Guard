// Cognito sign-in with Amplify Auth (email + password, SRP: the password never leaves the browser in clear).
// The user pool is admin-only: accounts are created with `aws cognito-idp admin-create-user`; no sign-up.
// VITE_USER_POOL_ID and VITE_USER_POOL_CLIENT_ID are public ids, not secrets. The client has no secret.
// Tokens are kept in sessionStorage: closing the tab signs you out. Amplify refreshes them.
import { Amplify } from "aws-amplify";
import { confirmSignIn, fetchAuthSession, getCurrentUser, signIn as amplifySignIn, signOut as amplifySignOut } from "aws-amplify/auth";
import { cognitoUserPoolsTokenProvider } from "aws-amplify/auth/cognito";
import { Hub, sessionStorage } from "aws-amplify/utils";

const USER_POOL_ID = import.meta.env.VITE_USER_POOL_ID || "";
const USER_POOL_CLIENT_ID = import.meta.env.VITE_USER_POOL_CLIENT_ID || "";
export const AUTH_CONFIGURED = Boolean(USER_POOL_ID && USER_POOL_CLIENT_ID);

if (AUTH_CONFIGURED) {
  Amplify.configure({ Auth: { Cognito: { userPoolId: USER_POOL_ID, userPoolClientId: USER_POOL_CLIENT_ID, loginWith: { email: true } } } });
  cognitoUserPoolsTokenProvider.setKeyValueStorage(sessionStorage);
}

const MESSAGES = {
  NotAuthorizedException: "Wrong email or password.",
  UserNotFoundException: "Wrong email or password.",
  PasswordResetRequiredException: "Password reset required. Ask the admin to reset it.",
  InvalidPasswordException: "That password does not meet the rules (12+ characters, upper and lower case, a number).",
  LimitExceededException: "Too many attempts. Wait a minute and try again.",
  TooManyRequestsException: "Too many attempts. Wait a minute and try again.",
  UserAlreadyAuthenticatedException: "Already signed in. Reload the page.",
};

function friendly(err) {
  return new Error(MESSAGES[err?.name] || err?.message || "Sign-in failed.");
}

/** {email} of the signed-in user, or null. */
export async function currentUser() {
  if (!AUTH_CONFIGURED) return null;
  try {
    const u = await getCurrentUser();
    return { email: u.signInDetails?.loginId || u.username };
  } catch {
    return null;
  }
}

/** Calls fn(user | null) whenever the user signs in or out (or the session cannot be refreshed). */
export function onAuthChange(fn) {
  return Hub.listen("auth", ({ payload }) => {
    if (["signedIn", "signedOut", "tokenRefresh_failure"].includes(payload.event)) currentUser().then(fn);
  });
}

/** Returns {done: true} or {newPasswordRequired: true} (first sign-in of an admin-created user). */
export async function signIn(email, password) {
  if (!AUTH_CONFIGURED) throw new Error("Set VITE_USER_POOL_ID and VITE_USER_POOL_CLIENT_ID in web/.env.");
  try {
    const { isSignedIn, nextStep } = await amplifySignIn({ username: email, password });
    if (isSignedIn) return { done: true };
    if (nextStep.signInStep === "CONFIRM_SIGN_IN_WITH_NEW_PASSWORD_REQUIRED") return { newPasswordRequired: true };
    throw new Error(`This sign-in step is not supported here: ${nextStep.signInStep}. Ask the admin.`);
  } catch (err) {
    throw err.name ? friendly(err) : err;
  }
}

export async function setNewPassword(newPassword) {
  try {
    const { isSignedIn, nextStep } = await confirmSignIn({ challengeResponse: newPassword });
    if (!isSignedIn) throw new Error(`This sign-in step is not supported here: ${nextStep.signInStep}.`);
  } catch (err) {
    throw err.name ? friendly(err) : err;
  }
}

export async function signOut() {
  try {
    await amplifySignOut();
  } catch {
    /* already signed out */
  }
}

/** The Cognito ID token for "Authorization: Bearer" (docs/contracts.md §3.0), or null if not signed in. */
export async function getToken() {
  if (!AUTH_CONFIGURED) return null;
  try {
    return (await fetchAuthSession()).tokens?.idToken?.toString() ?? null;   // refreshed by Amplify when needed
  } catch {
    return null;
  }
}

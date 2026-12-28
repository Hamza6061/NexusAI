"use strict";

const $ = (id) => document.getElementById(id);
let registering = false;
let busy = false;
let passwordVisible = false;
let emailEnabled = false;
let registrationMode = null;
let emailPurpose = null;
let requestedEmail = "";
let proofPasswordVisible = false;
let currentAccountId = null;

function status(message, error = false) {
    $("status").textContent = message;
    $("status").dataset.error = String(error);
}

function setBusy(value) {
    busy = value;
    $("account-form").setAttribute("aria-busy", String(value));
    $("email-request-form").setAttribute("aria-busy", String(value));
    $("email-complete-form").setAttribute("aria-busy", String(value));
    $("open-workspace").setAttribute("aria-disabled", String(value));
    for (const id of ["choose-login", "choose-register", "submit", "sign-out", "email", "password", "confirm-password", "toggle-password",
        "forgot-password", "proof-email", "request-code", "email-code", "proof-password",
        "proof-confirm", "toggle-proof-password", "complete-code", "resend-code",
        "change-proof-email", "cancel-email-flow", "invitation-code", "finish-onboarding"]) {
        $(id).disabled = value;
    }
}

function setPasswordVisibility(value) {
    passwordVisible = value;
    $("password").type = value ? "text" : "password";
    $("confirm-password").type = value && registering ? "text" : "password";
    const label = registering ? "passwords" : "password";
    $("toggle-password").textContent = (value ? "Hide " : "Show ") + label;
}

function clearPasswords() {
    $("password").value = "";
    $("confirm-password").value = "";
    setPasswordVisibility(false);
}

function setProofPasswordVisibility(value) {
    proofPasswordVisible = value;
    $("proof-password").type = value ? "text" : "password";
    $("proof-confirm").type = value ? "text" : "password";
    $("toggle-proof-password").textContent = value ? "Hide passwords" : "Show passwords";
}

function clearProofSecrets() {
    $("invitation-code").value = "";
    $("email-code").value = "";
    $("proof-password").value = "";
    $("proof-confirm").value = "";
    setProofPasswordVisibility(false);
}

function closeEmailFlow() {
    emailPurpose = null;
    requestedEmail = "";
    $("proof-email").value = "";
    clearProofSecrets();
    $("email-flow").hidden = true;
    $("email-request-form").hidden = true;
    $("email-complete-form").hidden = true;
    $("mode-switch").hidden = registrationMode === "closed";
    $("invitation-field").hidden = true;
    $("invitation-code").required = false;
    $("account-form").hidden = false;
}

function setMode(value) {
    closeEmailFlow();
    registering = value;
    $("choose-login").setAttribute("aria-pressed", String(!value));
    $("choose-register").setAttribute("aria-pressed", String(value));
    $("password").autocomplete = value ? "new-password" : "current-password";
    $("confirmation-field").hidden = !value;
    $("confirm-password").required = value;
    $("submit").textContent = value ? "Create account" : "Sign in";
    $("page-title").textContent = value ? "Create your account" : "Welcome back";
    $("page-description").textContent = value
        ? "Create an account for the private Nexumetria pilot."
        : "Sign in to continue to Nexumetria.";
    $("registration-closed").hidden = registrationMode !== "closed";
    $("forgot-password").hidden = !emailEnabled || value;
    clearPasswords();
    status("");
}

function announceAccountChange() {
    if (typeof BroadcastChannel === "undefined") return;
    const channel = new BroadcastChannel("nexusai-workspace-session");
    channel.postMessage("changed");
    channel.close();
}

function showAccount(account) {
    if (account && (
        typeof account.email !== "string" || !account.email.trim() ||
        typeof account.id !== "string" || !account.id.trim()
    )) {
        throw new Error("Invalid account response");
    }
    currentAccountId = account ? account.id : null;
    $("onboarding").hidden = true;
    $("signed-in").hidden = !account;
    $("signed-out").hidden = Boolean(account);
    $("account-email").textContent = account ? account.email : "";
    clearPasswords();
    if (account) {
        closeEmailFlow();
        $("forgot-password").hidden = true;
        $("email").value = "";
        $("page-title").textContent = "Your account";
        $("page-description").textContent = "Continue to your workspace or sign out.";
    } else {
        setMode(false);
    }
}

async function request(action, payload, accountId = null) {
    const options = {
        cache: "no-store", credentials: "same-origin", mode: "same-origin", redirect: "error",
    };
    if (action !== "me" && action !== "capabilities" && action !== "onboarding") {
        options.method = "POST";
        if (payload) {
            options.headers = {"Content-Type": "application/json"};
            options.body = JSON.stringify(payload);
        }
    }
    if (accountId !== null) {
        options.headers = {...options.headers, "X-NexusAI-Workspace": accountId};
    }
    return fetch("/api/v1/accounts/" + action, options);
}

async function loadOnboarding() {
    $("onboarding").hidden = true;
    const id = currentAccountId;
    if (!id || !/^[a-f0-9]{32}$/.test(id)) return;
    try {
        const response = await request("onboarding", undefined, id);
        if (response.status === 401 || response.status === 409) {
            showAccount(null);
            status("Account session changed. Sign in again.", true);
            return;
        }
        if (response.status !== 200) return;
        const value = await response.json();
        if (id === currentAccountId && value && value.pending === true) {
            $("onboarding").hidden = false;
        }
    } catch {
        // Optional introduction failure never blocks an authenticated workspace.
    }
}
$("finish-onboarding").addEventListener("click", async () => {
    const id = currentAccountId;
    if (busy || !id || $("signed-in").hidden || $("onboarding").hidden) return;
    setBusy(true);
    try {
        const response = await request("onboarding/complete", undefined, id);
        if (response.status === 401 || response.status === 409) {
            showAccount(null);
            status("Account session changed. Sign in again.", true);
            return;
        }
        if (response.status !== 200 || (await response.json())?.pending !== false) {
            throw new Error("Completion not confirmed.");
        }
        $("onboarding").hidden = true;
        status("Introduction completed. Your workspace is ready.");
    } catch {
        status("Could not save introduction progress. You can still open the workspace.", true);
    } finally {
        setBusy(false);
    }
});

async function initialise() {
    setBusy(true);
    try {
        const capabilityResponse = await request("capabilities");
        if (capabilityResponse.status !== 200) throw new Error("Account capabilities unavailable");
        const capabilities = await capabilityResponse.json();
        if (!capabilities || typeof capabilities.email_lifecycle_enabled !== "boolean" ||
            !["owner", "closed", "invitation"].includes(capabilities.registration_mode) ||
            (capabilities.registration_mode === "invitation" && !capabilities.email_lifecycle_enabled)) {
            throw new Error("Invalid account capabilities");
        }
        emailEnabled = capabilities.email_lifecycle_enabled;
        registrationMode = capabilities.registration_mode;
        const response = await request("me");
        if (response.status === 200) {
            const account = await response.json();
            if (!account) throw new Error("Invalid account response");
            showAccount(account);
            status("");
            await loadOnboarding();
        } else if (response.status === 401) {
            showAccount(null);
            status("");
        } else {
            status("Account service is unavailable.", true);
        }
    } catch {
        status("Unable to connect. Reload to try again.", true);
    } finally {
        setBusy(false);
    }
}

$("choose-login").addEventListener("click", () => { if (!busy && !$("signed-out").hidden && !emailPurpose) setMode(false); });
$("choose-register").addEventListener("click", () => {
    if (busy || $("signed-out").hidden || emailPurpose || registrationMode === "closed") return;
    if (emailEnabled) beginEmailFlow("register");
    else setMode(true);
});
$("toggle-password").addEventListener("click", () => {
    if (!busy && !$("signed-out").hidden && !$("account-form").hidden) setPasswordVisibility(!passwordVisible);
});

$("account-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy || $("signed-out").hidden || $("account-form").hidden || emailPurpose || (registering && (emailEnabled || registrationMode !== "owner"))) return;
    setPasswordVisibility(false);
    if (registering && $("password").value !== $("confirm-password").value) {
        status("Passwords do not match.", true);
        $("confirm-password").focus();
        return;
    }

    const action = registering ? "register" : "login";
    const payload = {email: $("email").value, password: $("password").value};
    setBusy(true);
    status(registering ? "Creating account…" : "Signing in…");
    try {
        const response = await request(action, payload);
        if (response.ok) {
            if (registering && response.status === 201) {
                setMode(false);
                status("Account created. Sign in with your password.");
            } else if (!registering && response.status === 200) {
                const account = await response.json();
                if (!account) throw new Error("Invalid account response");
                showAccount(account);
                announceAccountChange();
                status("");
                await loadOnboarding();
            } else {
                status("Account service returned an unexpected response. Reload to check your session.", true);
            }
        } else if (response.status === 409) {
            status("Unable to create this account.", true);
        } else if (response.status === 401) {
            status("Sign-in failed. Check your credentials.", true);
        } else if (response.status === 429) {
            status("Request limit reached. Try again later.", true);
        } else if (response.status === 422) {
            status("Check the email format and password length.", true);
        } else {
            status("Account service is unavailable.", true);
        }
    } catch {
        status("Connection failed. Try again.", true);
    } finally {
        payload.password = "";
        clearPasswords();
        setBusy(false);
        if (!$("signed-out").hidden) $("password").focus();
        else if (!$("signed-in").hidden) $("page-title").focus();
    }
});

function showEmailStage(complete) {
    clearProofSecrets();
    $("email-request-form").hidden = complete;
    $("email-complete-form").hidden = !complete;
    const registration = emailPurpose === "register";
    const invitation = registration && registrationMode === "invitation" && !complete;
    $("invitation-field").hidden = !invitation;
    $("invitation-code").required = invitation;
    $("page-title").textContent = complete
        ? (registration ? "Verify your email" : "Reset your password")
        : (registration ? "Create your account" : "Recover access");
    $("page-description").textContent = complete
        ? "Enter your email code and choose a new password."
        : (registration
            ? "Verify your email before creating your private pilot account."
            : "Request a code to recover your verified private pilot account.");
    $("request-guidance").textContent = registration
        ? (registrationMode === "invitation"
            ? "An invitation and matching email address are required to join the private pilot."
            : "If this address is eligible, a verification code can be sent.")
        : "Email recovery is available only for eligible, verified ordinary accounts. Contact the pilot operator if you cannot recover access.";
    $("complete-code").textContent = registration ? "Verify and create account" : "Reset password";
}

function beginEmailFlow(purpose) {
    if (!emailEnabled || busy || $("signed-out").hidden || (purpose === "register" && registrationMode === "closed")) return;
    const initialEmail = $("email").value;
    closeEmailFlow();
    clearPasswords();
    emailPurpose = purpose;
    $("proof-email").value = initialEmail;
    $("mode-switch").hidden = true;
    $("account-form").hidden = true;
    $("forgot-password").hidden = true;
    $("registration-closed").hidden = true;
    $("email-flow").hidden = false;
    showEmailStage(false);
    status("");
    $("proof-email").focus();
}

function emailFailure(response, completing) {
    if (response.status === 429) {
        status("Request limit reached. Try again later.", true);
    } else if (response.status === 400 && completing) {
        status("This code could not be used. Check it or request another code.", true);
    } else if (response.status === 422) {
        status(completing ? "Check the code and password requirements." : "Check the email format.", true);
    } else {
        status("Email account service is unavailable. Reload or try again later.", true);
    }
}

async function requestEmailCode(email) {
    const payload = {email};
    if (emailPurpose === "register" && registrationMode === "invitation") {
        if (!/^[A-Za-z0-9_-]{43}$/.test($("invitation-code").value)) {
            status("Enter the full invitation code.", true);
            $("invitation-code").focus();
            return;
        }
        payload.invitation = $("invitation-code").value;
    }
    clearProofSecrets();
    setBusy(true);
    status("Requesting code…");
    try {
        const response = await request("email/" + emailPurpose + "/request", payload);
        if (response.status === 202) {
            requestedEmail = email;
            showEmailStage(true);
            status("If the address is eligible, a code may arrive by email. Check your inbox or spam folder.");
        } else {
            emailFailure(response, false);
        }
    } catch {
        status("Connection failed. Try again.", true);
    } finally {
        if (payload.invitation) payload.invitation = "";
        setBusy(false);
        ($("email-complete-form").hidden ? $("proof-email") : $("email-code")).focus();
    }
}

$("forgot-password").addEventListener("click", () => {
    if (!$("forgot-password").hidden) beginEmailFlow("reset");
});
$("cancel-email-flow").addEventListener("click", () => {
    if (busy || !emailPurpose) return;
    setMode(false);
    $("email").focus();
});
$("change-proof-email").addEventListener("click", () => {
    if (busy || !emailPurpose || $("email-complete-form").hidden) return;
    requestedEmail = "";
    showEmailStage(false);
    status("");
    $("proof-email").focus();
});
$("toggle-proof-password").addEventListener("click", () => {
    if (!busy && emailPurpose && !$("email-complete-form").hidden) {
        setProofPasswordVisibility(!proofPasswordVisible);
    }
});
$("email-request-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy || !emailEnabled || !emailPurpose || $("email-request-form").hidden) return;
    await requestEmailCode($("proof-email").value);
});
$("resend-code").addEventListener("click", async () => {
    if (busy || !emailEnabled || !emailPurpose || $("email-complete-form").hidden || !requestedEmail) return;
    if (emailPurpose === "register" && registrationMode === "invitation") {
        $("proof-email").value = requestedEmail;
        showEmailStage(false);
        status("Enter your invitation again to request another code.");
        $("invitation-code").focus();
        return;
    }
    await requestEmailCode(requestedEmail);
});
$("email-complete-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy || !emailEnabled || !emailPurpose || $("email-complete-form").hidden) return;
    setProofPasswordVisibility(false);
    if (!/^[A-Za-z0-9_-]{43}$/.test($("email-code").value)) {
        status("Enter the full 43-character code from your email.", true);
        $("email-code").focus();
        return;
    }
    if ($("proof-password").value !== $("proof-confirm").value) {
        status("Passwords do not match.", true);
        $("proof-confirm").focus();
        return;
    }
    const registration = emailPurpose === "register";
    const payload = {code: $("email-code").value, password: $("proof-password").value};
    setBusy(true);
    status(registration ? "Verifying code…" : "Resetting password…");
    try {
        const response = await request("email/" + emailPurpose + "/complete", payload);
        if (registration && response.status === 201) {
            const account = await response.json();
            if (!account || typeof account.id !== "string" || !account.id.trim() ||
                typeof account.email !== "string" || !account.email.trim()) {
                throw new Error("Invalid account response");
            }
            setMode(false);
            $("email").value = account.email;
            status("Account created. Sign in with your new password.");
        } else if (!registration && response.status === 204) {
            setMode(false);
            $("email").value = "";
            announceAccountChange();
            status("Password reset. Sign in with the email that received the code and your new password.");
        } else {
            emailFailure(response, true);
        }
    } catch {
        status("Completion could not be confirmed. Try signing in or request another code.", true);
    } finally {
        payload.code = "";
        payload.password = "";
        clearProofSecrets();
        setBusy(false);
        (emailPurpose ? $("email-code") : $("email")).focus();
    }
});

$("open-workspace").addEventListener("click", (event) => {
    if (busy || $("signed-in").hidden) event.preventDefault();
});

$("sign-out").addEventListener("click", async () => {
    if (busy || $("signed-in").hidden) return;
    setBusy(true);
    status("Signing out…");
    try {
        const response = await request("logout");
        if (response.status !== 204) {
            status("Sign-out could not be confirmed. Try again.", true);
            return;
        }
        showAccount(null);
        announceAccountChange();
        status("Signed out of your account. Owner access remains active.");
    } catch {
        status("Sign-out could not be confirmed. Try again.", true);
    } finally {
        setBusy(false);
        if (!$("signed-out").hidden) $("email").focus();
    }
});

// Clear transient secrets before the browser preserves a page in history.
// Revalidate capability and session if the browser restores that cached page.
window.addEventListener("pagehide", () => {
    clearPasswords();
    clearProofSecrets();
});
window.addEventListener("pageshow", (event) => {
    if (event.persisted) window.location.reload();
});

initialise();

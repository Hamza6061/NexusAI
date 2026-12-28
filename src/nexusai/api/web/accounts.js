"use strict";

const $ = (id) => document.getElementById(id);
let registering = false;
let busy = false;
let passwordVisible = false;

function status(message, error = false) {
    $("status").textContent = message;
    $("status").dataset.error = String(error);
}

function setBusy(value) {
    busy = value;
    $("account-form").setAttribute("aria-busy", String(value));
    $("open-workspace").setAttribute("aria-disabled", String(value));
    for (const id of ["choose-login", "choose-register", "submit", "sign-out", "email", "password", "confirm-password", "toggle-password"]) {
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

function setMode(value) {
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
    $("signed-in").hidden = !account;
    $("signed-out").hidden = Boolean(account);
    $("account-email").textContent = account ? account.email : "";
    clearPasswords();
    if (account) {
        $("email").value = "";
        $("page-title").textContent = "Your account";
        $("page-description").textContent = "Continue to your workspace or sign out.";
    } else {
        setMode(false);
    }
}

async function request(action, payload) {
    const options = {cache: "no-store", credentials: "same-origin"};
    if (action !== "me") {
        options.method = "POST";
        if (payload) {
            options.headers = {"Content-Type": "application/json"};
            options.body = JSON.stringify(payload);
        }
    }
    return fetch("/api/v1/accounts/" + action, options);
}

async function initialise() {
    setBusy(true);
    try {
        const response = await request("me");
        if (response.ok) {
            const account = await response.json();
            if (!account) throw new Error("Invalid account response");
            showAccount(account);
            status("");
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

$("choose-login").addEventListener("click", () => { if (!busy) setMode(false); });
$("choose-register").addEventListener("click", () => { if (!busy) setMode(true); });
$("toggle-password").addEventListener("click", () => {
    if (!busy && !$("signed-out").hidden) setPasswordVisibility(!passwordVisible);
});

$("account-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy || $("signed-out").hidden) return;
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

initialise();

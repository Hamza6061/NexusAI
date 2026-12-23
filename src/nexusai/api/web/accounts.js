"use strict";

const $ = (id) => document.getElementById(id);
let registering = false;
let busy = false;

function status(message, error = false) {
    $("status").textContent = message;
    $("status").dataset.error = String(error);
}

function setBusy(value) {
    busy = value;
    for (const id of ["choose-login", "choose-register", "submit", "sign-out", "email", "password", "confirm-password"]) {
        $(id).disabled = value;
    }
}

function clearPasswords() {
    $("password").value = "";
    $("confirm-password").value = "";
}

function setMode(value) {
    registering = value;
    $("choose-login").setAttribute("aria-pressed", String(!value));
    $("choose-register").setAttribute("aria-pressed", String(value));
    $("password").autocomplete = value ? "new-password" : "current-password";
    $("confirmation-field").hidden = !value;
    $("confirm-password").required = value;
    $("submit").textContent = value ? "Create account" : "Sign in";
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
    $("signed-in").hidden = !account;
    $("signed-out").hidden = Boolean(account);
    $("account-email").textContent = account ? account.email : "";
    clearPasswords();
    if (account) $("email").value = "";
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
            showAccount(await response.json());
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

$("account-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy) return;
    if (registering && $("password").value !== $("confirm-password").value) {
        status("Passwords do not match.", true);
        return;
    }

    const action = registering ? "register" : "login";
    const payload = {email: $("email").value, password: $("password").value};
    setBusy(true);
    status(registering ? "Creating account…" : "Signing in…");
    try {
        const response = await request(action, payload);
        if (response.ok) {
            if (registering) {
                setMode(false);
                status("Account created. Sign in with your password.");
                $("password").focus();
            } else {
                showAccount(await response.json());
                announceAccountChange();
                status("");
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
    }
});

$("sign-out").addEventListener("click", async () => {
    if (busy) return;
    setBusy(true);
    status("Signing out…");
    try {
        const response = await request("logout");
        if (!response.ok) {
            status("Sign-out could not be confirmed. Try again.", true);
            return;
        }
        showAccount(null);
        announceAccountChange();
        setMode(false);
        status("Signed out of your account. Owner access remains active.");
    } catch {
        status("Sign-out could not be confirmed. Try again.", true);
    } finally {
        setBusy(false);
    }
});

initialise();

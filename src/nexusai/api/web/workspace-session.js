"use strict";

(function (root) {
    function createClient({fetcher = (...args) => fetch(...args), onInvalid = () => {}} = {}) {
        let identity = null;
        let invalid = false;

        function invalidate() {
            if (invalid) return;
            invalid = true;
            onInvalid();
        }

        async function context() {
            const response = await fetcher("/api/v1/workspace/context", {
                cache: "no-store", credentials: "same-origin", redirect: "error"
            });
            if (!response.ok) throw new Error("Workspace authentication failed.");
            const value = await response.json();
            if (!value || typeof value.isolated !== "boolean" ||
                (value.isolated ? typeof value.account_id !== "string" ||
                    !/^[a-f0-9]{32}$/.test(value.account_id) : value.account_id !== null)) {
                throw new Error("Invalid workspace identity.");
            }
            return value;
        }

        async function initialize() {
            if (invalid || identity) throw new Error("Workspace already initialized or closed.");
            try {
                identity = await context();
                if (invalid) throw new Error("Workspace closed.");
                return identity.isolated;
            } catch (error) {
                invalidate();
                throw error;
            }
        }

        async function verify() {
            if (invalid || !identity) throw new Error("Workspace unavailable.");
            try {
                const latest = await context();
                if (latest.isolated !== identity.isolated ||
                    latest.account_id !== identity.account_id || invalid) {
                    throw new Error("Workspace identity changed.");
                }
            } catch (error) {
                invalidate();
                throw error;
            }
        }

        async function request(url, options = {}) {
            if (!identity || invalid) throw new Error("Workspace closed.");
            if (typeof url !== "string" || !url.startsWith("/") ||
                url.startsWith("//") || /[\\\s]/.test(url)) {
                throw new Error("Only relative workspace requests are allowed.");
            }
            const headers = new Headers(options.headers);
            if (identity.isolated) headers.set("X-NexusAI-Workspace", identity.account_id);
            else headers.delete("X-NexusAI-Workspace");
            const response = await fetcher(url, {
                ...options, headers, cache: "no-store",
                credentials: "same-origin", redirect: "error"
            });
            if (invalid || response.headers.get("X-NexusAI-Workspace-Invalid") === "1" ||
                (identity.isolated && response.status === 401)) {
                invalidate();
                throw new Error("Workspace changed. Sign in again.");
            }
            return response;
        }

        return Object.freeze({
            initialize, request, verify, invalidate,
            get isolated() { return identity?.isolated === true; },
            get closed() { return invalid; },
        });
    }

    const api = Object.freeze({createClient});
    if (typeof module !== "undefined" && module.exports) module.exports = api;
    else root.NexusWorkspace = api;
})(globalThis);

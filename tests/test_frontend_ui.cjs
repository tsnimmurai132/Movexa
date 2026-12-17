// Run with: node --test tests/test_frontend_ui.cjs
// Exercises the actual inline script with a small DOM and a mocked HTTP boundary.
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");
const assert = require("node:assert/strict");

const html = fs.readFileSync(path.join(__dirname, "../index.html"), "utf8");
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const shipmentFields = {
  sender_name: " Sender Customer ", sender_phone: "+971 501234567",
  receiver_name: "Receiver Customer", receiver_phone: "+971 509876543",
  origin_address: "Marina Building 1", dest_address: "Building 2",
  origin_region: "Dubai", dest_region: "Abu Dhabi", weight: "2.000",
  shipment_type: "EXPRESS"
};
const shipment = {
  tracking_id: "MX-TEST-1", current_status: "CREATED", currency: "AED",
  cost: "67.50", origin_region: "Dubai", destination_region: "Abu Dhabi",
  shipment_type: "EXPRESS"
};

class Element {
  constructor(id = "") {
    this.id = id;
    this.children = [];
    this.listeners = {};
    this.attributes = {};
    this.classes = new Set();
    this.classList = { toggle: (name, active) => active ? this.classes.add(name) : this.classes.delete(name) };
    this.disabled = false;
    this.hidden = false;
    this.type = "password";
    this.valid = true;
    this._text = "";
  }
  set textContent(value) { this._text = String(value ?? ""); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(""); }
  set innerHTML(_) { throw new Error("Untrusted values must not be rendered as HTML"); }
  addEventListener(type, handler) { this.listeners[type] = handler; }
  setAttribute(name, value) { this.attributes[name] = value; }
  appendChild(child) { this.children.push(child); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this._text = ""; this.children = children; }
  reportValidity() { return this.valid; }
  reset() { this.resets = (this.resets || 0) + 1; }
  focus() { this.focused = true; }
  scrollIntoView() { this.scrolled = true; }
}

function environment({ stored = {}, responses = [] } = {}) {
  const elements = new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(match => [match[1], new Element(match[1])]));
  const values = {
    "login-form": { email: " customer@example.com ", password: " password with spaces " },
    "shipment-form": { ...shipmentFields }
  };
  const storage = new Map(Object.entries(stored)), queue = [...responses], requests = [], alerts = [], listeners = {}, logs = [];
  const byId = id => {
    assert.ok(elements.has(id), `Element #${id} exists in the actual HTML`);
    return elements.get(id);
  };
  const context = vm.createContext({
    console: { log: (...args) => logs.push(args.join(" ")) },
    document: {
      body: new Element("body"), getElementById: byId,
      createElement: () => new Element(),
      createTextNode: text => ({ textContent: String(text) })
    },
    localStorage: {
      getItem: key => storage.get(key) ?? null,
      setItem: (key, value) => storage.set(key, String(value)),
      removeItem: key => storage.delete(key)
    },
    window: { addEventListener: (type, fn) => listeners[type] = fn },
    alert: message => alerts.push(message),
    atob: value => Buffer.from(value, "base64").toString("binary"),
    FormData: class {
      constructor(form) { this.entries = Object.entries(values[form.id]); }
      get(key) { return this.entries.find(entry => entry[0] === key)?.[1] ?? null; }
      [Symbol.iterator]() { return this.entries[Symbol.iterator](); }
    },
    fetch: async (url, options) => {
      requests.push({ url, options });
      assert.ok(queue.length, `Expected a queued response for ${url}`);
      const next = queue.shift();
      if (next instanceof Error) throw next;
      if (typeof next === "function") return next();
      return {
        ok: (next.status || 200) < 400, status: next.status || 200,
        json: async () => { if (next.invalidJSON) throw new Error("Not JSON"); return next.body; }
      };
    }
  });
  vm.runInContext(script, context);
  return {
    byId, storage, queue, requests, alerts, listeners, values, logs,
    run: expression => vm.runInContext(expression, context),
    submit: formId => byId(formId).listeners.submit({ preventDefault() {} })
  };
}

test("customer login, shipment creation, history, and server logout work together", async () => {
  const e = environment();
  e.storage.set("access_token", "stale-fallback");
  e.queue.push({ body: { access_token: "customer-jwt", role: "CUSTOMER" } }, { body: [] });
  await e.submit("login-form");
  assert.equal(e.requests[0].url, "http://127.0.0.1:8000/api/auth/login");
  assert.equal(e.requests[0].options.headers.Authorization, undefined);
  assert.deepEqual(JSON.parse(e.requests[0].options.body), { email: "customer@example.com", password: " password with spaces " });
  assert.equal(e.storage.get("token"), "customer-jwt");
  assert.equal(e.storage.has("access_token"), false);
  assert.equal(e.byId("login-form").hidden, true);
  assert.equal(e.byId("account-session").hidden, false);
  assert.equal(e.byId("session-label").textContent, "Signed in");

  e.queue.push({ status: 201, body: shipment }, { body: [shipment] });
  await e.submit("shipment-form");
  const request = e.requests[2];
  assert.equal(request.url, "http://127.0.0.1:8000/api/shipments");
  assert.equal(request.options.method, "POST");
  assert.equal(request.options.headers.Authorization, "Bearer customer-jwt");
  assert.equal(request.options.headers["Content-Type"], "application/json");
  const body = JSON.parse(request.options.body);
  const { dest_region, ...expectedFields } = shipmentFields;
  assert.deepEqual(body, { ...expectedFields, sender_name: "Sender Customer", destination_region: dest_region });
  assert.equal(body.weight, "2.000");
  assert.ok(e.alerts[0].includes("MX-TEST-1") && e.alerts[0].includes("AED 67.50"));
  assert.ok(e.byId("shipments-body").textContent.includes("Created"));
  assert.ok(e.byId("shipments-body").textContent.includes("Dubai→Abu Dhabi"));
  assert.equal(e.byId("shipment-count").textContent, "1 shipment");
  assert.equal(e.byId("shipments-table").hidden, false);
  assert.equal(e.byId("shipment-form").resets, 1);
  assert.equal(e.byId("create-shipment").disabled, false);

  e.queue.push({ status: 204 });
  await e.byId("logout-button").listeners.click();
  assert.ok(e.requests.at(-1).url.endsWith("/api/auth/logout"));
  assert.equal(e.requests.at(-1).options.headers.Authorization, "Bearer customer-jwt");
  assert.equal(e.storage.size, 0);
  assert.equal(e.byId("login-form").hidden, false);
  assert.equal(e.byId("shipments-body").children.length, 0);
});

test("logged-out submissions alert and focus the same-page login without fetching", async () => {
  const e = environment();
  await e.submit("shipment-form");
  assert.equal(e.alerts.at(-1), "Please login first");
  assert.equal(e.requests.length, 0);
  assert.equal(e.byId("login-email").focused, true);
});

test("API diagnostics retain useful payloads and errors without exposing credentials", async () => {
  const e = environment();
  const password = "unique-private-password-123";
  const token = "unique-private-customer-token";
  e.values["login-form"].password = password;
  e.queue.push({ body: { access_token: token, token_type: "bearer", role: "CUSTOMER" } }, { body: [] });
  await e.submit("login-form");
  e.queue.push({ status: 422, body: {
    detail: [
      { loc: ["body", "password"], msg: "Credential rejected", input: password },
      { loc: ["body", "sender_phone"], msg: "Invalid phone", input: "invalid phone" }
    ],
    diagnostics: { Authorization: `Bearer ${token}`, refresh_token: token }
  } });
  await e.submit("shipment-form");

  assert.equal(JSON.parse(e.requests[0].options.body).password, password);
  assert.equal(e.requests[0].options.headers["Content-Type"], "application/json");
  assert.equal(e.requests[2].options.headers.Authorization, `Bearer ${token}`);
  const output = e.logs.join("\n");
  assert.ok(!output.includes(password));
  assert.ok(!output.includes(token));
  assert.ok(output.includes('"password":"[REDACTED]"'));
  assert.ok(output.includes('"access_token":"[REDACTED]"'));
  assert.ok(output.includes('"Authorization":"Bearer [REDACTED]"'));
  assert.ok(output.includes('"status":422'));
  assert.ok(output.includes('"sender_name":"Sender Customer"'));
  assert.ok(output.includes('"input":"invalid phone"'));
  assert.ok(output.includes('"msg":"Credential rejected","input":"[REDACTED]"'));
  assert.ok(e.logs.every(line => line.startsWith("[Movexa API]")));
});

test("bad credentials, invalid responses and network errors stay editable", async () => {
  for (const [response, expected] of [
    [{ status: 401, body: { detail: "Incorrect email or password" } }, "Incorrect email or password"],
    [{ body: { access_token: "", role: "CUSTOMER" } }, "valid access token"],
    [{ status: 500, invalidJSON: true }, "Request failed (500)"],
    [new Error("offline"), "Cannot reach Movexa"]
  ]) {
    const e = environment(); e.queue.push(response);
    await e.submit("login-form");
    assert.ok(e.byId("login-message").textContent.includes(expected));
    assert.equal(e.byId("login-button").disabled, false);
    assert.equal(e.byId("login-form").resets, undefined);
    assert.equal(e.storage.size, 0);
  }
});

test("expired JWT clears both stored keys and restores the login UI", async () => {
  const e = environment(); e.storage.set("token", "expired"); e.storage.set("access_token", "old");
  e.queue.push({ status: 401, body: { detail: "Invalid or expired token" } });
  await e.run("loadMyShipments()");
  assert.equal(e.storage.size, 0);
  assert.equal(e.byId("login-form").hidden, false);
  assert.ok(e.byId("login-message").textContent.includes("Please login again"));
  assert.equal(e.byId("refresh-shipments").disabled, false);
});

test("shipment validation errors preserve form data and restore submit", async () => {
  const e = environment(); e.storage.set("access_token", "jwt");
  e.queue.push({ status: 422, body: { detail: [{ loc: ["body", "sender_phone"], msg: "Invalid phone" }] } });
  await e.submit("shipment-form");
  assert.equal(e.alerts.at(-1), "sender_phone: Invalid phone");
  assert.equal(e.byId("shipment-form").resets, undefined);
  assert.equal(e.byId("create-shipment").disabled, false);
});

test("history refresh failure does not turn successful creation into a failed submission", async () => {
  const e = environment(); e.storage.set("token", "jwt");
  e.queue.push({ status: 201, body: shipment }, new Error("offline"));
  await e.submit("shipment-form");
  assert.equal(e.alerts.length, 1);
  assert.ok(e.alerts[0].includes("Shipment created!"));
  assert.ok(e.byId("shipment-message").textContent.includes("Shipment created!"));
  assert.ok(e.byId("shipments-message").textContent.includes("Cannot reach Movexa"));
});

test("history paginates, safely renders text, and supports empty and malformed responses", async () => {
  const e = environment(); e.storage.set("token", "jwt");
  const unsafe = { ...shipment, tracking_id: "<img src=x onerror=alert(1)>" };
  e.queue.push({ body: Array.from({ length: 100 }, () => shipment) }, { body: [unsafe] });
  await e.run("loadMyShipments()");
  assert.ok(e.requests[1].url.includes("offset=100&limit=100"));
  assert.equal(e.byId("shipments-body").children.length, 101);
  assert.ok(e.byId("shipments-body").children.at(-1).textContent.includes(unsafe.tracking_id));
  e.queue.push({ body: [] }); await e.run("loadMyShipments()");
  assert.equal(e.byId("shipments-table").hidden, true);
  assert.ok(e.byId("empty-title").textContent.includes("first parcel"));
  e.queue.push({ body: { invalid: true } }); await e.run("loadMyShipments()");
  assert.ok(e.byId("shipments-message").textContent.includes("invalid shipment list"));
});

test("stale 401 cannot sign out or overwrite a newer account", async () => {
  const e = environment(); e.storage.set("token", "old-jwt");
  let release;
  e.queue.push(() => new Promise(resolve => { release = resolve; }));
  const pending = e.run("loadMyShipments()");
  e.storage.set("token", "new-jwt");
  e.queue.push({ body: [{ ...shipment, tracking_id: "NEW-ACCOUNT" }] });
  await e.run("loadMyShipments()");
  release({ ok: false, status: 401, json: async () => ({ detail: "expired" }) });
  await pending;
  assert.equal(e.storage.get("token"), "new-jwt");
  assert.ok(e.byId("shipments-body").textContent.includes("NEW-ACCOUNT"));
});

test("duplicate login is blocked while a request is in progress", async () => {
  const e = environment(); let release;
  e.queue.push(() => new Promise(resolve => { release = resolve; }), { body: [] });
  const pending = e.submit("login-form");
  await e.submit("login-form");
  assert.equal(e.requests.length, 1);
  release({ ok: true, status: 200, json: async () => ({ access_token: "jwt", role: "CUSTOMER" }) });
  await pending;
  assert.equal(e.requests.length, 2);
  assert.equal(e.byId("login-button").disabled, false);
});

test("password visibility control updates its accessible state", () => {
  const e = environment();
  e.byId("toggle-password").listeners.click();
  assert.equal(e.byId("login-password").type, "text");
  assert.equal(e.byId("toggle-password").attributes["aria-pressed"], "true");
  e.byId("toggle-password").listeners.click();
  assert.equal(e.byId("login-password").type, "password");
  assert.equal(e.byId("toggle-password").attributes["aria-label"], "Show password");
});

const jwt = claims => `eyJhbGciOiJIUzI1NiJ9.${Buffer.from(JSON.stringify(claims)).toString("base64url")}.signature`;
const parcel = { ...shipment, shipment_id: 12, current_branch_id: 7, assigned_driver_id: null };
const manager = { user_id: 2, role: "BRANCH_MANAGER", branch_id: 7, full_name: "Branch Manager" };
const settle = () => new Promise(resolve => setImmediate(resolve));

test("manager login resolves branch through the real profile endpoint before loading parcels", async () => {
  const e = environment();
  e.queue.push({ body: { access_token: jwt({ sub: "2", role: "BRANCH_MANAGER" }), role: "BRANCH_MANAGER" } },
    { body: manager }, { body: [parcel] });
  await e.submit("login-form");
  assert.ok(e.requests[1].url.endsWith("/api/users/me"));
  assert.ok(e.requests[2].url.endsWith("/branches/7/parcels?offset=0&limit=100"));
  assert.equal(e.byId("manager-dashboard").hidden, false);
  assert.equal(e.byId("admin-dashboard").hidden, true);
  assert.equal(e.byId("create-panel").hidden, true);
  assert.ok(e.byId("parcels-body").textContent.includes("Unassigned"));
  assert.equal(JSON.parse(e.storage.get("user")).branch_id, 7);
  assert.equal(e.storage.get("movexa_user_token"), e.storage.get("token"));
  assert.ok(e.requests.slice(1).every(request => request.options.headers.Authorization === `Bearer ${e.storage.get("token")}`));
});

test("reload restores role from JWT, resolves missing branch, and reuses a token-bound cached profile", async () => {
  const token = jwt({ sub: "2", role: "BRANCH_MANAGER" });
  const e = environment({ stored: { token }, responses: [{ body: manager }, { body: [parcel] }] });
  assert.equal(e.byId("manager-dashboard").hidden, false);
  await settle();
  assert.equal(e.requests.length, 2);
  assert.ok(e.byId("parcels-body").textContent.includes("MX-TEST-1"));
  const cached = environment({ stored: Object.fromEntries(e.storage), responses: [{ body: [] }] });
  await settle();
  assert.equal(cached.requests.length, 1);
  assert.ok(cached.requests[0].url.includes("/branches/7/parcels"));
});

test("a profile for another token or subject cannot supply the manager branch", async () => {
  const token = jwt({ sub: "2", role: "BRANCH_MANAGER" });
  const e = environment({ stored: { token, user: JSON.stringify({ ...manager, user_id: 99, branch_id: 999 }), movexa_user_token: "other-token" },
    responses: [{ body: manager }, { body: [] }] });
  await settle();
  assert.ok(e.requests[0].url.endsWith("/api/users/me"));
  assert.ok(e.requests[1].url.includes("/branches/7/parcels"));
  assert.ok(!e.requests.some(request => request.url.includes("/branches/999")));
});

test("missing branch fails clearly and refresh retries profile resolution", async () => {
  const e = environment({ stored: { token: jwt({ sub: "2", role: "BRANCH_MANAGER" }) }, responses: [{ body: { ...manager, branch_id: null } }] });
  await settle();
  assert.equal(e.requests.length, 1);
  assert.ok(e.byId("parcels-message").textContent.includes("no assigned branch"));
  e.queue.push({ body: manager }, { body: [parcel] });
  await e.byId("refresh-parcels").listeners.click();
  assert.equal(e.byId("parcels-table").hidden, false);
  assert.equal(e.byId("refresh-parcels").disabled, false);
});

test("all manager mutations send exact payloads, notify success, and refresh branch parcels", async () => {
  const token = jwt({ sub: "2", role: "BRANCH_MANAGER", branch_id: 7 });
  const e = environment({ stored: { token }, responses: [{ body: [parcel] }] });
  await settle();
  for (const action of [
    { form: "assign-shipment-form", button: "assign-shipment-button", fields: { shipment_id: "12" }, method: "POST", path: "/branches/assign-shipment", payload: { shipment_id: 12 }, success: "Shipment assigned to your branch successfully" },
    { form: "status-form", button: "status-button", fields: { shipment_id: "12", new_status: "PICKED_UP", note: " Collected " }, method: "PATCH", path: "/branches/shipments/12/status", payload: { new_status: "PICKED_UP", note: "Collected" }, success: "Shipment status updated successfully" },
    { form: "transfer-form", button: "transfer-button", fields: { shipment_id: "12", to_branch_id: "8" }, method: "POST", path: "/branches/transfer", payload: { shipment_id: 12, to_branch_id: 8 }, success: "Shipment transferred successfully" },
    { form: "assign-driver-form", button: "assign-driver-button", fields: { shipment_id: "12", driver_id: "3" }, method: "POST", path: "/branches/assign-driver", payload: { shipment_id: 12, driver_id: 3 }, success: "Driver assigned successfully" }
  ]) {
    e.values[action.form] = action.fields;
    e.byId(action.button).textContent = "Action";
    let release;
    e.queue.push(() => new Promise(resolve => { release = resolve; }), { body: [parcel] });
    const before = e.requests.length;
    const pending = e.submit(action.form);
    assert.equal(e.byId(action.button).textContent, "Loading...");
    assert.equal(e.byId(action.button).disabled, true);
    await e.submit(action.form);
    assert.equal(e.requests.length, before + 1);
    const request = e.requests.at(-1);
    assert.ok(request.url.endsWith(action.path));
    assert.equal(request.options.method, action.method);
    assert.equal(request.options.headers.Authorization, `Bearer ${token}`);
    assert.deepEqual(JSON.parse(request.options.body), action.payload);
    release({ ok: true, status: 200, json: async () => parcel });
    await pending;
    assert.ok(e.requests.at(-1).url.includes("/branches/7/parcels"));
    assert.equal(e.byId("toast").textContent, action.success);
    assert.equal(e.byId(action.button).textContent, "Action");
    assert.equal(e.byId(action.button).disabled, false);
  }
});

test("manager mutation errors keep fields; successful operations survive a refresh failure", async () => {
  const e = environment({ stored: { token: jwt({ sub: "2", role: "BRANCH_MANAGER", branch_id: 7 }) }, responses: [{ body: [] }] });
  await settle();
  e.values["transfer-form"] = { shipment_id: "12", to_branch_id: "8" };
  e.queue.push({ status: 409, body: { detail: "Invalid shipment status transition" } });
  await e.submit("transfer-form");
  assert.ok(e.byId("transfer-message").textContent.includes("Invalid shipment status transition"));
  const resets = e.byId("transfer-form").resets || 0;
  e.queue.push({ body: parcel }, new Error("offline"));
  await e.submit("transfer-form");
  assert.equal(e.byId("transfer-message").textContent, "Shipment transferred successfully");
  assert.equal(e.byId("transfer-form").resets, resets + 1);
  assert.ok(e.byId("parcels-message").textContent.includes("Cannot reach Movexa"));
  assert.equal(e.byId("transfer-button").disabled, false);
});

test("admin branch create and partial update omit blanks and preserve false", async () => {
  const e = environment();
  e.queue.push({ body: { access_token: jwt({ sub: "1", role: "ADMIN" }), role: "ADMIN" } });
  await e.submit("login-form");
  assert.equal(e.byId("admin-dashboard").hidden, false);
  assert.equal(e.byId("manager-dashboard").hidden, true);
  assert.equal(e.requests.length, 1);
  e.values["branch-create-form"] = { name: " Marina ", location: " Dubai Marina ", region: " Dubai " };
  e.queue.push({ status: 201, body: { branch_id: 8 } });
  await e.submit("branch-create-form");
  assert.ok(e.requests.at(-1).url.endsWith("/branches"));
  assert.equal(e.requests.at(-1).options.method, "POST");
  assert.deepEqual(JSON.parse(e.requests.at(-1).options.body), { name: "Marina", location: "Dubai Marina", region: "Dubai" });
  assert.ok(e.byId("branch-create-message").textContent.includes("Branch ID: 8"));
  e.values["branch-update-form"] = { branch_id: "8", name: "", location: " ", region: "", is_active: "false" };
  e.queue.push({ body: { branch_id: 8 } });
  await e.submit("branch-update-form");
  assert.equal(e.requests.at(-1).options.method, "PUT");
  assert.ok(e.requests.at(-1).url.endsWith("/branches/8"));
  assert.deepEqual(JSON.parse(e.requests.at(-1).options.body), { is_active: false });
  const before = e.requests.length;
  e.values["branch-update-form"].is_active = "";
  await e.submit("branch-update-form");
  assert.equal(e.requests.length, before);
  assert.ok(e.byId("branch-update-message").textContent.includes("at least one"));
  assert.equal(e.byId("branch-update-button").disabled, false);
});

test("tracking stays public while signed in and renders escaped timeline values", async () => {
  const e = environment();
  e.storage.set("token", "signed-in-token");
  e.values["tracking-form"] = { tracking_id: " MX /1? " };
  const unsafe = "<img src=x onerror=alert(1)>";
  e.queue.push({ body: { tracking_id: unsafe, current_status: "RECEIVED_AT_BRANCH", history: [
    { old_status: null, new_status: "CREATED", timestamp: "2026-12-17T10:00:00Z", note: unsafe },
    { old_status: "PICKED_UP", new_status: "RECEIVED_AT_BRANCH", timestamp: "2026-12-17T11:00:00Z", note: null }
  ] } });
  await e.submit("tracking-form");
  assert.ok(e.requests[0].url.endsWith("/tracking/MX%20%2F1%3F"));
  assert.equal(e.requests[0].options.headers.Authorization, undefined);
  assert.equal(e.byId("tracked-id").textContent, unsafe);
  assert.equal(e.byId("tracked-status").textContent, "Received at branch");
  assert.ok(e.byId("tracking-history").textContent.includes(unsafe));
  assert.ok(e.byId("tracking-history").textContent.includes("Picked up → Received at branch"));
  assert.equal(e.byId("tracking-history").children.length, 2);
  assert.equal(e.byId("tracking-result").hidden, false);
});

test("tracking errors are friendly and restore the loading button", async () => {
  for (const response of [{ status: 404, body: { detail: "Shipment not found" } }, new Error("offline"), { status: 500, invalidJSON: true }]) {
    const e = environment();
    e.values["tracking-form"] = { tracking_id: "missing" };
    e.byId("track-button").textContent = "Track";
    e.queue.push(response);
    await e.submit("tracking-form");
    assert.equal(e.byId("tracking-result").hidden, true);
    assert.equal(e.byId("track-button").textContent, "Track");
    assert.equal(e.byId("track-button").disabled, false);
    assert.ok(e.byId("tracking-message").classes.has("error"));
    assert.ok(e.byId("toast").classes.has("error"));
  }
});

test("registration uses the existing public contract and preserves password spaces", async () => {
  const e = environment();
  e.byId("auth-switch").listeners.click();
  assert.equal(e.byId("register-form").hidden, false);
  e.values["register-form"] = { full_name: " New Customer ", email: " new@example.com ", phone: "+971 501234567", password: " password with spaces ", region: " Dubai ", address: " " };
  e.queue.push({ status: 201, body: { user_id: 10, role: "CUSTOMER" } });
  await e.submit("register-form");
  assert.ok(e.requests[0].url.endsWith("/api/auth/register"));
  assert.equal(e.requests[0].options.headers.Authorization, undefined);
  assert.deepEqual(JSON.parse(e.requests[0].options.body), { full_name: "New Customer", email: "new@example.com", phone: "+971 501234567", password: " password with spaces ", region: "Dubai" });
  assert.equal(e.byId("login-form").hidden, false);
  assert.equal(e.byId("register-form").hidden, true);
  assert.equal(e.byId("login-email").value, "new@example.com");
  assert.equal(e.byId("register-button").disabled, false);
});

test("a delayed manager response cannot repopulate parcels after logout", async () => {
  const e = environment({ stored: { token: jwt({ sub: "2", role: "BRANCH_MANAGER", branch_id: 7 }) }, responses: [{ body: [] }] });
  await settle();
  let release;
  e.queue.push(() => new Promise(resolve => { release = resolve; }));
  const pending = e.run("loadBranchParcels()");
  await settle();
  e.queue.push({ status: 204 });
  await e.byId("logout-button").listeners.click();
  assert.equal(e.byId("manager-dashboard").hidden, true);
  assert.equal(e.storage.size, 0);
  release({ ok: true, status: 200, json: async () => [parcel] });
  await pending;
  assert.equal(e.byId("parcels-body").children.length, 0);
  assert.equal(e.byId("refresh-parcels").disabled, false);
});

test("driver and super-admin roles do not expose either restricted dashboard", async () => {
  for (const role of ["DRIVER", "SUPER_ADMIN"]) {
    const e = environment({ stored: { token: jwt({ sub: "3", role }) } });
    await settle();
    assert.equal(e.byId("manager-dashboard").hidden, true);
    assert.equal(e.byId("admin-dashboard").hidden, true);
    assert.equal(e.requests.length, 0);
  }
});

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

function environment() {
  const elements = new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(match => [match[1], new Element(match[1])]));
  const values = {
    "login-form": { email: " customer@example.com ", password: " password with spaces " },
    "shipment-form": { ...shipmentFields }
  };
  const storage = new Map(), queue = [], requests = [], alerts = [], listeners = {}, logs = [];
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

test("bad credentials, invalid responses, staff accounts and network errors stay editable", async () => {
  for (const [response, expected] of [
    [{ status: 401, body: { detail: "Incorrect email or password" } }, "Incorrect email or password"],
    [{ body: { access_token: "staff-jwt", role: "ADMIN" } }, "customer account"],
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

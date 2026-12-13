"use strict";

const {categories, products, rates, featured} = window.KORZINKA_CATALOG;
const byId = new Map(products.map(product => [product.id, product]));
const byCategory = new Map(categories.map(item => [item.id, item]));
const categoryIcons = ["milk", "beef", "fish", "croissant", "apple", "wheat", "candy",
  "cup-soda", "cooking-pot", "popcorn", "spray-can"];
const featuredIds = new Set(featured);
const defaultProducts = [...featured.map(id => byId.get(id)).filter(Boolean),
  ...products.filter(product => !featuredIds.has(product.id))];
const currency = new Intl.NumberFormat("ru-RU", {style: "currency", currency: "RUB", maximumFractionDigits: 0});
const date = new Intl.DateTimeFormat("ru-RU", {dateStyle: "long", timeStyle: "short"});
const money = amount => currency.format(amount);
const $ = selector => document.querySelector(selector);
const icon = name => '<svg class="icon" aria-hidden="true"><use href="#i-' + name + '"></use></svg>';
const escape = text => String(text).replace(/[&<>"']/g, char => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[char]);

const key = "korzinka-cart-v2";
function load() {
  try {
    return JSON.parse(localStorage.getItem(key)) || {};
  } catch {
    return {};
  }
}
const saved = load();
const cart = new Map(Object.entries(saved.cart || {}).filter(([id, count]) =>
  byId.has(id) && Number.isInteger(count) && count > 0 && count <= 99));
const orders = [];
let pendingSubmission = saved.pendingSubmission || null;
let checkoutDraft = saved.checkoutDraft || null;
let ordersError = "";
let ordersLoading = false;
let ordersLoaded = false;
let review = saved.review || null;
let mode = saved.mode === "pickup" ? "pickup" : "delivery";
let view = "shop";
let category = "all";
let group = "";
let limit = null;
let sheetView = "cart";
let telegram;
let paying = false;
const pageSize = 18;
const cartDialog = $("#cart-dialog");

function save() {
  try {
    localStorage.setItem(key, JSON.stringify({cart: Object.fromEntries(cart), review, mode, pendingSubmission, checkoutDraft}));
  } catch {
    // The current session still works if browser storage is unavailable.
  }
}

function announce(text) {
  $("#announcement").textContent = text;
}

function haptic(strength = "light") {
  telegram?.HapticFeedback?.impactOccurred(strength);
}

function totals() {
  let count = 0;
  let amount = 0;
  for (const [id, quantity] of cart) {
    count += quantity;
    amount += byId.get(id).price * quantity;
  }
  return {count, amount};
}

function stepper(product, motion = "") {
  const count = cart.get(product.id) || 0;
  const name = escape(product.name);
  const added = motion === "up" && count === 1;
  const add = '<button type="button" class="add" data-delta="1" aria-label="Добавить: ' + name + '"' +
    (count >= 99 ? " disabled" : "") + '>' + icon("plus") + '</button>';
  if (!count) return add;
  return '<button type="button" class="' + (added ? "fresh" : "") +
    '" data-delta="-1" aria-label="Убрать: ' + name + '">' + icon("minus") + '</button>' +
    '<span class="count"><span class="' + (motion ? "changed " + motion : "") + '">' + count + '</span></span>' + add;
}

function productRow(product) {
  const symbol = categoryIcons[Number(product.category.slice(1))];
  const marker = icon(symbol ? "category-" + symbol : "basket");
  const meta = product.size || product.group;
  return '<article class="product" data-category-tone="' + escape(product.category) +
    '"><span class="product-marker" aria-hidden="true">' + marker + '</span>' +
    '<div class="product-body"><h3 class="product-heading">' + escape(product.name) + '</h3>' +
    '<p class="product-meta">' + escape(meta) + '</p></div><div class="product-tail"><span class="price">' +
    money(product.price) + '</span><div class="stepper ' + (cart.has(product.id) ? "" : "empty") +
    '" data-product="' + escape(product.id) + '">' + stepper(product) + '</div></div></article>';
}

function normalize(input) {
  return input.toLowerCase().replaceAll("ё", "е").trim();
}

function renderCatalog() {
  const query = normalize($("#search").value);
  const allProducts = !query && category === "all";
  const display = allProducts ? defaultProducts : products.filter(product => {
    if (category !== "all" && product.category !== category) return false;
    if (group && product.group !== group) return false;
    const categoryName = byCategory.get(product.category).name;
    const text = normalize([product.name, product.size, product.group, categoryName].join(" "));
    return query.split(/\s+/).every(word => text.includes(word));
  });
  const visibleCount = limit ?? pageSize;
  const title = query ? "Результаты поиска" : category === "all" ? "Каталог" : byCategory.get(category).short;
  $("#catalog-title").textContent = title;
  $("#result-count").textContent = allProducts ? "" : "Найдено: " + display.length;
  $("#catalog").innerHTML = display.length
    ? display.slice(0, visibleCount).map(productRow).join("")
    : '<p class="message">Товары не найдены. Попробуйте другой запрос или категорию.</p>';
  $("#load-more").hidden = visibleCount >= display.length;
}

function setCategory(id) {
  category = id;
  document.documentElement.dataset.categoryTone = category;
  syncTelegramColors();
  group = "";
  limit = null;
  document.querySelectorAll(".category").forEach(button => {
    button.setAttribute("aria-pressed", String(button.dataset.category === id));
  });
  const select = $("#subcategory");
  $("#subcategory-control").hidden = id === "all";
  const groups = [...new Set(products.filter(product => product.category === id).map(product => product.group))];
  select.replaceChildren(new Option("Все подкатегории", ""), ...groups.map(name => new Option(name, name)));
  renderCatalog();
  const catalog = $("#catalog");
  if (matchMedia("(prefers-reduced-motion: no-preference)").matches) {
    catalog.getAnimations().forEach(animation => animation.cancel());
    catalog.animate([{opacity: .68, transform: "translateY(4px)"}, {opacity: 1, transform: "none"}],
      {duration: 210, easing: "ease-out"});
  }
}

$("#categories").innerHTML = [{id: "all", short: "Все товары"}, ...categories].map(item =>
  '<button class="category" type="button" data-category="' + item.id + '" aria-pressed="' +
  (item.id === "all") + '">' + escape(item.short) + '</button>').join("");
$("#search").addEventListener("input", () => { limit = null; renderCatalog(); });
$("#subcategory").addEventListener("change", event => { group = event.target.value; limit = null; renderCatalog(); });
$("#load-more").addEventListener("click", () => { limit = (limit ?? pageSize) + pageSize; renderCatalog(); });

function renderTotals(animate = false) {
  const {count, amount} = totals();
  const button = $("#open-cart");
  const total = $("#cart-total");
  const badge = $("#cart-count");
  total.hidden = count === 0;
  $("#cart-label").hidden = count > 0;
  total.textContent = money(amount);
  badge.hidden = count === 0;
  badge.textContent = count > 99 ? "99+" : count;
  button.setAttribute("aria-label", count ? "Корзина · " + money(amount) : "Корзина");
  if (animate) {
    button.classList.remove("bump");
    requestAnimationFrame(() => requestAnimationFrame(() => button.classList.add("bump")));
  }
}

function changeQuantity(element, amount) {
  const id = element.dataset.product;
  const count = Math.min(99, (cart.get(id) || 0) + amount);
  if (count > 0) cart.set(id, count);
  else cart.delete(id);
  const product = byId.get(id);
  const motion = amount > 0 ? "up" : "down";
  const source = document.activeElement;
  const focusInStepper = element.contains(source);
  const focusAction = source?.dataset.delta;
  for (const step of document.querySelectorAll("[data-product]")) {
    if (step.dataset.product !== id) continue;
    step.classList.toggle("empty", count <= 0);
    step.innerHTML = stepper(product, motion);
  }
  if (cartDialog.open && sheetView === "cart") {
    if (count === 0) {
      element.closest(".cart-line")?.remove();
      if (!cart.size) renderSheet();
    } else {
      const match = [...cartDialog.querySelectorAll("[data-product]")].find(step => step.dataset.product === id);
      if (match) match.closest(".cart-line").querySelector("p").textContent = count + " × " + money(product.price);
    }
    const subtotal = $("#sheet-subtotal");
    if (subtotal) subtotal.textContent = money(totals().amount);
  }
  if (focusInStepper) {
    const target = element.querySelector('[data-delta="' + focusAction + '"]:not(:disabled)') ||
      element.querySelector("button:not(:disabled)");
    if (element.isConnected) target?.focus({preventScroll: true});
    else cartDialog.querySelector(".sheet-head button")?.focus({preventScroll: true});
  }
  haptic();
  renderTotals(true);
  save();
  announce(product.name + " — " + Math.max(0, count) + " в корзине");
}

function updateMode(next, feedback = true) {
  mode = next;
  const control = $("#fulfillment");
  control.dataset.mode = mode;
  control.querySelectorAll("button").forEach(button =>
    button.setAttribute("aria-pressed", String(button.dataset.mode === mode)));
  if (feedback) {
    haptic();
    save();
  }
}

function openSheet() {
  if (paying) return;
  sheetView = "cart";
  renderSheet();
  cartDialog.showModal();
  syncBack();
}

function renderSheet() {
  const title = $("#sheet-title");
  const content = $("#sheet-content");
  if (sheetView === "cart") {
    title.textContent = "Корзина";
    if (!cart.size) {
      content.innerHTML = '<p class="muted">Корзина пуста. Добавьте продукты из каталога.</p>' +
        '<form method="dialog" class="sheet-actions"><button class="button primary">К покупкам</button></form>';
      return;
    }
    content.innerHTML = [...cart.entries()].map(([id, count]) => {
      const product = byId.get(id);
      return '<div class="cart-line"><div><h3>' + escape(product.name) + '</h3><p>' + count + ' × ' +
        money(product.price) + '</p></div><div class="stepper" data-product="' + escape(id) + '">' +
        stepper(product) + '</div></div>';
    }).join("") + '<div class="sheet-actions"><p class="total-line">Товары <strong id="sheet-subtotal">' +
      money(totals().amount) + '</strong></p><button class="button primary" type="button" data-checkout>Оформить заказ ' +
      icon("arrow") + '</button><button class="text-button" type="button" data-clear>Очистить корзину</button></div>';
    return;
  }
  if (sheetView === "checkout") {
    title.textContent = "Оформление";
    content.innerHTML = '<form id="checkout-form" class="checkout" aria-labelledby="sheet-title" method="post" action="/api/orders"><fieldset><legend>Получение заказа</legend>' +
      '<label class="rate"><input type="radio" name="fulfillment" value="delivery"' + (mode === "delivery" ? " checked" : "") +
      '> Доставка</label><label class="rate"><input type="radio" name="fulfillment" value="pickup"' +
      (mode === "pickup" ? " checked" : "") + '> Самовывоз</label></fieldset>' +
      '<fieldset id="address"><legend>Адрес доставки</legend><div class="address-grid">' +
      '<label class="address-field">Город (обязательно)<input name="city" autocomplete="address-level2" placeholder="Санкт-Петербург" maxlength="80"></label>' +
      '<label class="address-field">Индекс<input name="postal" autocomplete="postal-code" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" placeholder="190000"></label>' +
      '<label class="address-field wide">Улица и дом (обязательно)<input name="street" autocomplete="address-line1" maxlength="160" placeholder="Название улицы, дом"></label></div></fieldset>' +
      '<fieldset id="shipping-rates"><legend>Тариф доставки</legend>' + rates.map((rate, index) =>
        '<label class="rate"><input type="radio" name="shipping" value="' + rate.id +
        '"' + (index === rates.length - 1 ? " checked" : "") + '> ' + escape(rate.title) +
        '<strong>' + money(rate.price) + '</strong></label>').join("") + '</fieldset>' +
      '<p class="total-line">Итого <strong id="checkout-total"></strong></p>' +
      '<p class="muted">Заказ будет отправлен в Telegram магазину. Онлайн-оплата не выполняется.</p><p id="checkout-error" role="alert" tabindex="-1"></p>' +
      '<button class="button primary" type="submit">Отправить заказ</button>' +
      '<button class="text-button" type="button" data-return-cart>Вернуться к корзине</button></form>';
    const form = $("#checkout-form");
    if (checkoutDraft) {
      for (const name of ["city", "postal", "street"]) form.elements[name].value = checkoutDraft[name] || "";
      const shipping = form.querySelector('input[name="shipping"][value="' + CSS.escape(checkoutDraft.shipping || "") + '"]');
      if (shipping) shipping.checked = true;
    }
    form.addEventListener("input", () => {
      checkoutDraft = Object.fromEntries(["city", "postal", "street", "shipping"].map(name => [name, form.elements[name].value || ""]));
      save();
    });
    form.addEventListener("change", event => {
      if (event.target.name === "fulfillment") updateMode(event.target.value);
      syncCheckout();
    });
    form.addEventListener("submit", placeOrder);
    syncCheckout();
    return;
  }
  const order = orders[0];
  title.textContent = "Заказ оформлен";
  content.innerHTML = '<div class="success-mark">' + icon("check") + '</div><p>Заказ № ' +
    escape(order.id) + ' отправлен в Telegram магазину. Онлайн-оплата не выполнялась.</p>' +
    (order.customerNotified === false ? '<p class="muted">Не удалось отправить копию вам в личный чат. Заказ уже получен магазином. Нажмите /start в боте для будущих уведомлений.</p>' : "") + '<div class="sheet-actions">' +
    '<button class="button primary" type="button" data-view="orders">Смотреть заказ ' + icon("arrow") +
    '</button></div>';
}

function activeRate() {
  const picked = $("#shipping-rates input:checked");
  return mode === "delivery" ? rates.find(rate => rate.id === picked?.value) : null;
}

function syncCheckout() {
  const shipping = mode === "delivery";
  $("#address").hidden = !shipping;
  $("#shipping-rates").hidden = !shipping;
  $("#address").disabled = !shipping;
  $("#shipping-rates").disabled = !shipping;
  for (const name of ["city", "street"]) $("#checkout-form").elements[name].required = shipping;
  $("#checkout-total").textContent = money(totals().amount + (activeRate()?.price || 0));
}

async function api(path, options = {}) {
  const initData = telegram?.initData;
  if (!initData) throw new Error("Чтобы отправить заказ, откройте магазин через Telegram-бота.");
  const apiBase = (window.KORZINKA_CONFIG?.apiBaseUrl || "").replace(/\/$/, "");
  if (!apiBase && location.hostname.endsWith(".github.io")) {
    throw new Error("Оформление временно недоступно. Магазин ещё подключает приём заказов.");
  }
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 45000);
  try {
    const response = await fetch(apiBase + path, {
      ...options, signal: controller.signal,
      headers: {"Content-Type": "application/json", "X-Telegram-Init-Data": initData, ...options.headers},
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Не удалось выполнить запрос. Попробуйте позже.");
    return result;
  } catch (error) {
    if (error instanceof TypeError || error.name === "AbortError" || error instanceof SyntaxError) {
      throw new Error("Нет ответа сервера. Корзина сохранена. Проверьте раздел «Заказы» и повторите отправку, не меняя корзину.");
    }
    throw error;
  } finally {
    clearTimeout(timeout);
  }
}

async function placeOrder(event) {
  event.preventDefault();
  if (paying || !cart.size) return;
  const form = event.currentTarget;
  const values = new FormData(form);
  if (mode === "delivery") {
    for (const name of ["city", "street"]) {
      const field = form.elements[name];
      if (!String(values.get(name) || "").trim()) {
        field.value = "";
        field.reportValidity();
        return;
      }
    }
  }
  const errorBox = $("#checkout-error");
  errorBox.textContent = "";
  const payload = {
    items: [...cart].map(([id, quantity]) => ({id, quantity})), mode,
    shippingId: activeRate()?.id || null,
    address: Object.fromEntries(["postal", "city", "street"].map(name => [name, String(values.get(name) || "").trim()])),
  };
  // Reuse the key after network failures and page reloads, scoped to this Telegram user.
  const fingerprint = JSON.stringify([telegram?.initDataUnsafe?.user?.id, payload]);
  if (pendingSubmission?.fingerprint !== fingerprint) {
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    pendingSubmission = {fingerprint, key: [...bytes].map(byte => byte.toString(16).padStart(2, "0")).join("")};
  }
  save();
  paying = true;
  const button = form.querySelector('[type="submit"]');
  const controls = [...form.elements].map(control => [control, control.disabled]);
  for (const [control] of controls) control.disabled = true;
  form.setAttribute("aria-busy", "true");
  button.textContent = "Отправляем заказ…";
  try {
    const {order} = await api("/api/orders", {
      method: "POST", headers: {"Idempotency-Key": pendingSubmission.key}, body: JSON.stringify(payload),
    });
    orders.splice(0, orders.length, order, ...orders.filter(item => item.id !== order.id));
    cart.clear();
    pendingSubmission = null;
    checkoutDraft = null;
    save();
    renderCatalog();
    renderTotals();
    sheetView = "success";
    renderSheet();
    announce("Заказ отправлен магазину");
    telegram?.HapticFeedback?.notificationOccurred("success");
    if (cartDialog.open) $("#sheet-content button").focus({preventScroll: true});
  } catch (error) {
    errorBox.textContent = error.message;
    if (cartDialog.open) errorBox.focus({preventScroll: true});
  } finally {
    paying = false;
    form.removeAttribute("aria-busy");
    for (const [control, disabled] of controls) control.disabled = disabled;
    button.textContent = "Отправить заказ";
  }
}

function renderOrders() {
  if (!ordersLoaded && !ordersError && !orders.length) {
    $("#orders").innerHTML = '<p class="message" role="status">Загружаем заказы…</p>';
    return;
  }
  const notice = ordersError ? '<p class="message" role="alert">' + escape(ordersError) +
    (orders.length ? ' Статусы могут быть устаревшими.' : '') +
    '</p><button class="button secondary" type="button" data-refresh-orders>Повторить загрузку</button>' : "";
  $("#orders").innerHTML = notice + (orders.length ? orders.map(order =>
    '<article class="panel order-card"><h2>Заказ № ' + escape(order.id) + '</h2><p class="muted">' +
    date.format(order.date) + '</p><p class="order-detail">' +
    order.items.map(item => escape(item.name) + ' × ' + item.quantity).join(", ") +
    '</p><p class="order-detail">' + escape(order.fulfillment) +
    (order.address ? " · " + escape(order.address) : "") + '</p><p class="order-detail"><strong>' +
    money(order.amount) + '</strong> · не оплачен</p><p class="order-detail muted">' +
    (order.accepted ? "Заказ принят: " + escape(order.courier || "Курьер") :
      order.status === "sent" ? "Передан магазину" : "Отправка требует проверки. Уточните у магазина.") + '</p></article>').join("")
    : ordersError ? "" : '<p class="message">Оформленные заказы появятся здесь.</p>');
}

async function refreshOrders() {
  if (ordersLoading) return;
  ordersLoading = true;
  try {
    const result = await api("/api/orders");
    orders.splice(0, orders.length, ...result.orders);
    ordersError = "";
    ordersLoaded = true;
  } catch (error) {
    ordersError = error.message;
  } finally {
    ordersLoading = false;
  }
  if (view === "orders") renderOrders();
}

$("#rating").innerHTML = Array.from({length: 5}, (_, index) => {
  const rating = index + 1;
  return '<input class="sr-only" type="radio" name="rating" id="star-' + rating + '" value="' +
    rating + '" required><label class="star" for="star-' + rating + '"><span class="sr-only">' +
    rating + ' из 5</span>' + icon("star") + '</label>';
}).join("");

$("#rating").addEventListener("change", event => {
  const rating = Number(event.target.value);
  document.querySelectorAll(".star").forEach((star, index) => star.classList.toggle("filled", index < rating));
  haptic();
});

function renderReview() {
  $("#review-form").hidden = Boolean(review);
  $("#reviews").innerHTML = review
    ? '<article class="panel"><div class="review-score">' + icon("star") + '<strong>' + review.rating +
      ' / 5</strong></div><p class="review-text">' + escape(review.text) + '</p></article>'
    : "";
}

$("#review-form").addEventListener("submit", event => {
  event.preventDefault();
  const values = new FormData(event.currentTarget);
  const text = String(values.get("review") || "").trim();
  if (!text) {
    $("#review-text").value = "";
    $("#review-text").reportValidity();
    return;
  }
  review = {rating: Number(values.get("rating")), text};
  save();
  renderReview();
  announce("Отзыв сохранён на этом устройстве");
  telegram?.HapticFeedback?.notificationOccurred("success");
});

function setView(next) {
  if (cartDialog.open) cartDialog.close();
  if (view === next) return;
  view = next;
  document.documentElement.dataset.view = view;
  syncTelegramColors();
  for (const name of ["shop", "orders", "reviews"]) {
    const section = $("#" + name + "-view");
    section.hidden = name !== view;
    section.classList.toggle("view-enter", name === view);
  }
  document.querySelectorAll(".tabs button").forEach(button => {
    if (button.dataset.view === view) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  if (view === "orders") { renderOrders(); refreshOrders(); }
  if (view === "reviews") renderReview();
  window.scrollTo(0, 0);
  syncBack();
}

document.addEventListener("click", event => {
  const button = event.target.closest("button");
  if (!button || paying) return;
  if (button.hasAttribute("data-refresh-orders")) refreshOrders();
  if (button.dataset.view) setView(button.dataset.view);
  if (button.dataset.mode) updateMode(button.dataset.mode);
  if (button.dataset.category) setCategory(button.dataset.category);
  if (button.dataset.delta) changeQuantity(button.closest("[data-product]"), Number(button.dataset.delta));
  if (button.hasAttribute("data-checkout")) {
    sheetView = "checkout";
    renderSheet();
    $("#checkout-form input").focus({preventScroll: true});
  }
  if (button.hasAttribute("data-return-cart")) {
    sheetView = "cart";
    renderSheet();
    $("[data-checkout]")?.focus({preventScroll: true});
  }
  if (button.hasAttribute("data-clear")) {
    cart.clear();
    save();
    renderCatalog();
    renderTotals();
    renderSheet();
    $("#sheet-content button")?.focus({preventScroll: true});
  }

});

$("#open-cart").addEventListener("click", openSheet);
$("#about-button").addEventListener("click", () => {
  $("#about-dialog").showModal();
  syncBack();
});

function syncTelegramColors() {
  if (!telegram?.isVersionAtLeast("6.1")) return;
  const color = getComputedStyle(document.documentElement).getPropertyValue("--page-bg").trim();
  telegram.setBackgroundColor(color);
  if (telegram.isVersionAtLeast("6.9")) telegram.setHeaderColor(color);
}

function syncBack() {
  const back = telegram?.BackButton;
  if (!back) return;
  if (view !== "shop" || document.querySelector("dialog[open]")) back.show();
  else back.hide();
}

for (const dialog of document.querySelectorAll("dialog")) {
  dialog.addEventListener("close", syncBack);
  if (!("closedBy" in dialog)) {
    const outside = event => {
      const rect = dialog.getBoundingClientRect();
      return event.clientX < rect.left || event.clientX > rect.right ||
        event.clientY < rect.top || event.clientY > rect.bottom;
    };
    let pressedOutside = false;
    dialog.addEventListener("pointerdown", event => { pressedOutside = outside(event); });
    dialog.addEventListener("pointerup", event => {
      if (pressedOutside && outside(event)) dialog.close();
      pressedOutside = false;
    });
  }
}

if (/tgWebApp/.test(location.hash + location.search)) {
  const script = document.createElement("script");
  script.src = "https://telegram.org/js/telegram-web-app.js";
  script.onload = () => {
    telegram = window.Telegram?.WebApp;
    if (!telegram) return;
    syncTelegramColors();
    telegram.ready();
    telegram.expand();
    if (telegram.isVersionAtLeast("6.1")) {
      telegram.BackButton.onClick(() => {
        const dialog = document.querySelector("dialog[open]");
        if (dialog) dialog.close();
        else setView("shop");
      });
    }
    syncBack();
    if (view === "orders") refreshOrders();
  };
  script.onerror = () => announce("Не удалось подключиться к Telegram. Откройте магазин заново.");
  document.head.append(script);
}

updateMode(mode, false);
renderCatalog();
renderTotals();

setInterval(() => {
  if (view === "orders" && !document.hidden && telegram?.initData) refreshOrders();
}, 15000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && view === "orders") refreshOrders();
});

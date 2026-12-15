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

let key = "korzinka-cart-v2";
let storageOwner = null;
function load() {
  try {
    return JSON.parse(localStorage.getItem(key)) || {};
  } catch {
    return {};
  }
}
let saved = load();
const cart = new Map(Object.entries(saved.cart || {}).filter(([id, count]) =>
  byId.has(id) && Number.isInteger(count) && count > 0 && count <= 99));
const orders = [];
let pendingSubmission = saved.pendingSubmission || null;
let checkoutDraft = saved.checkoutDraft || null;
let ordersError = "";
let ordersLoading = false;
let ordersLoaded = false;
let reviewDraft = saved.review || null;
let mode = saved.mode === "pickup" ? "pickup" : "delivery";
let view = "shop";
let category = "all";
let group = "";
let limit = null;
let sheetView = "cart";
let telegram;
let paying = false;
let account = null;
let accountLoading = false;
let accountError = "";
let workspace = "customer";
let courierScope = "available";
let courierBusy = false;
let courierEpoch = 0;
const courierData = {available: [], mine: []};
const courierLoaded = {available: false, mine: false};
const courierErrors = {available: "", mine: ""};
const courierRequests = {available: null, mine: null};
const pageSize = 18;
const cartDialog = $("#cart-dialog");

function save() {
  try {
    localStorage.setItem(key, JSON.stringify({cart: Object.fromEntries(cart), review: reviewDraft, mode, pendingSubmission, checkoutDraft, workspace}));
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
  if (paying || workspace !== "customer") return;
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
      (account?.testPayments ? '<p class="muted">Тестовая оплата в Telegram. Деньги не списываются.</p>' : '') +
      '<p id="checkout-error" role="alert" tabindex="-1"></p>' +
      '<button class="button primary" type="submit">' + checkoutAction() + '</button>' +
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
    escape(order.id) + (order.status === "sent" || order.accepted ? (order.mode === "pickup" ?
      ' оформлен на самовывоз.' : ' передан магазину.') : ' сохранён. Статус передачи указан в разделе «Заказы».') +
    (order.paymentStatus === "test_paid" ? ' Тестовая оплата подтверждена.</p>' : '</p>') +
    (order.customerNotified === false ? '<p class="muted">Не удалось отправить копию вам в личный чат. Заказ сохранён в разделе «Заказы». Нажмите /start в боте для будущих уведомлений.</p>' : "") + '<div class="sheet-actions">' +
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
  if (!initData) throw new Error("Откройте магазин через Telegram-бота.");
  const apiBase = (window.KORZINKA_CONFIG?.apiBaseUrl || "").replace(/\/$/, "");
  if (!apiBase && location.hostname.endsWith(".github.io")) {
    throw new Error("Сервер магазина ещё не подключён. Попробуйте позже.");
  }
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 45000);
  try {
    const response = await fetch(apiBase + path, {
      ...options, signal: controller.signal,
      headers: {"Content-Type": "application/json", "X-Telegram-Init-Data": initData, ...options.headers},
    });
    const result = await response.json();
    if (!response.ok) {
      const error = new Error(result.error || "Не удалось выполнить запрос. Попробуйте позже.");
      error.status = response.status;
      throw error;
    }
    return result;
  } catch (error) {
    if (error instanceof TypeError || error.name === "AbortError" || error instanceof SyntaxError) {
      if (path.startsWith("/api/courier")) {
        throw new Error("Нет ответа сервера. Проверьте раздел «Мои доставки» перед повторным действием.");
      }
      if (path === "/api/reviews") {
        throw new Error("Нет ответа сервера. Текст остался в форме. Проверьте канал или повторите запрос.");
      }
      if (path === "/api/me") throw new Error("Не удалось связаться с магазином. Попробуйте войти ещё раз позже.");
      throw new Error("Нет ответа сервера. Корзина сохранена. Проверьте раздел «Заказы» и повторите отправку, не меняя корзину.");
    }
    throw error;
  } finally {
    clearTimeout(timeout);
  }
}

function checkoutAction() {
  return account?.testPayments ? "Оплатить в Telegram" : "Отправить заказ";
}

async function confirmInvoice(order, invoiceUrl) {
  if (invoiceUrl) {
    if (typeof telegram?.openInvoice !== "function" || !telegram.isVersionAtLeast("6.1")) {
      throw new Error("Обновите Telegram, чтобы открыть окно оплаты.");
    }
    const result = await new Promise(resolve => telegram.openInvoice(invoiceUrl, resolve));
    if (result === "cancelled") throw new Error("Оплата отменена. Корзина сохранена.");
    if (result === "failed") throw new Error("Telegram не подтвердил оплату. Проверьте раздел «Заказы».");
  }
  for (let attempt = 0; attempt < 8; attempt++) {
    const result = await api("/api/orders/" + encodeURIComponent(order.id));
    if (result.order.paymentStatus === "test_paid") return result.order;
    await new Promise(resolve => setTimeout(resolve, 750));
  }
  throw new Error("Ждём подтверждение Telegram. Проверьте раздел «Заказы» перед повторной оплатой.");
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
    items: [...cart].map(([id, quantity]) => ({id, quantity})), mode, paymentFlow: "telegram",
    shippingId: activeRate()?.id || null,
    address: Object.fromEntries(["postal", "city", "street"].map(name => [name, String(values.get(name) || "").trim()])),
  };
  // Reuse the key after network failures and page reloads, scoped to this Telegram user.
  const fingerprint = JSON.stringify([telegram?.initDataUnsafe?.user?.id, {items: payload.items, mode: payload.mode,
    shippingId: payload.shippingId, address: payload.address}]);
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
    const checkout = await api("/api/orders", {
      method: "POST", headers: {"Idempotency-Key": pendingSubmission.key}, body: JSON.stringify(payload),
    });
    const order = checkout.order.status === "awaiting_payment"
      ? await confirmInvoice(checkout.order, checkout.invoiceUrl) : checkout.order;
    orders.splice(0, orders.length, order, ...orders.filter(item => item.id !== order.id));
    cart.clear();
    pendingSubmission = null;
    checkoutDraft = null;
    save();
    renderCatalog();
    renderTotals();
    sheetView = "success";
    renderSheet();
    announce(order.paymentStatus === "test_paid" ? "Тестовая оплата подтверждена" : "Заказ оформлен");
    telegram?.HapticFeedback?.notificationOccurred("success");
    if (cartDialog.open) $("#sheet-content button").focus({preventScroll: true});
  } catch (error) {
    errorBox.textContent = error.message;
    if (cartDialog.open) errorBox.focus({preventScroll: true});
  } finally {
    paying = false;
    form.removeAttribute("aria-busy");
    for (const [control, disabled] of controls) control.disabled = disabled;
    button.textContent = checkoutAction();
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
    money(order.amount) + '</strong> · ' + (order.paymentStatus === "test_paid" ? "тестовая оплата" : "не оплачен") + '</p><p class="order-detail muted">' +
    (order.status === "completed" ? (order.mode === "pickup" ? "Заказ выдан" : "Заказ доставлен") :
      order.accepted ? "Заказ принят: " + escape(order.courier || "Курьер") :
      order.status === "sent" ? (order.mode === "pickup" ? "Оформлен на самовывоз" : "Передан магазину") :
      order.status === "sending" ? "Передаём заказ магазину" : "Отправка требует проверки. Уточните у магазина.") + '</p></article>').join("")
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
  const review = account?.review;
  $("#review-form").hidden = !account || Boolean(review);
  const result = $("#reviews");
  if (review?.status === "published") {
    result.innerHTML = '<article class="panel"><p>Отзыв опубликован.</p><div class="review-score">' +
      icon("star") + '<strong>' + escape(String(review.rating)) + ' / 5</strong></div>' +
      '<p class="review-text">' + escape(review.text) + '</p></article>';
  } else {
    result.textContent = review ? "Публикация ещё не подтверждена. Проверьте канал отзывов или свяжитесь с магазином." :
      account ? "" : "Чтобы оставить отзыв, войдите через Telegram.";
  }
}

$("#review-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector('[type="submit"]');
  if (button.disabled || !account) return;
  const values = new FormData(form);
  const text = String(values.get("review") || "").trim();
  if (!text) {
    $("#review-text").value = "";
    $("#review-text").reportValidity();
    return;
  }
  const authorId = account.id;
  const rating = Number(values.get("rating"));
  const errorBox = $("#review-error");
  errorBox.textContent = "";
  reviewDraft = {rating, text};
  save();
  button.disabled = true;
  button.textContent = "Публикуем…";
  try {
    const {review} = await api("/api/reviews", {method: "POST", body: JSON.stringify({rating, text})});
    if (account?.id !== authorId) return;
    account.review = review;
    reviewDraft = null;
    form.reset();
    save();
    if (view === "reviews") renderReview();
  } catch (error) {
    if (account?.id === authorId) errorBox.textContent = error.message;
  } finally {
    button.disabled = false;
    button.textContent = "Опубликовать отзыв";
  }
});

function bindAccountStorage(id) {
  if (storageOwner === id) return false;
  const migrating = storageOwner === null;
  const guest = {cart: Object.fromEntries(cart), review: reviewDraft, mode, pendingSubmission, checkoutDraft};
  key = "korzinka-account-v1:" + id;
  const stored = load();
  saved = Object.keys(stored).length ? stored : migrating ? guest : {};
  storageOwner = id;
  cart.clear();
  for (const [productId, count] of Object.entries(saved.cart || {})) {
    if (byId.has(productId) && Number.isInteger(count) && count > 0 && count <= 99) cart.set(productId, count);
  }
  pendingSubmission = saved.pendingSubmission || null;
  checkoutDraft = saved.checkoutDraft || null;
  reviewDraft = saved.review || null;
  $("#review-text").value = reviewDraft?.text || "";
  const draftRating = $(`#star-${Number(reviewDraft?.rating) || 5}`);
  if (draftRating) draftRating.checked = true;
  $("#review-error").textContent = "";
  mode = saved.mode === "pickup" ? "pickup" : "delivery";
  orders.length = 0;
  ordersLoaded = false;
  ordersError = "";
  courierEpoch++;
  for (const scope of ["available", "mine"]) {
    courierData[scope] = [];
    courierLoaded[scope] = false;
    courierErrors[scope] = "";
  }
  if (migrating) {
    try { localStorage.removeItem("korzinka-cart-v2"); } catch { /* Storage is optional. */ }
  }
  updateMode(mode, false);
  renderCatalog();
  renderTotals();
  if (cartDialog.open && sheetView === "cart") renderSheet();
  return true;
}

function renderProfile() {
  const content = $("#profile");
  if (!account) {
    const loading = accountLoading || (!telegram && /tgWebApp/.test(location.hash + location.search) && !accountError);
    content.innerHTML = loading ? '<p class="message" role="status">Подключаем аккаунт Telegram…</p>' :
      '<div class="panel account-panel"><h3 class="title-2">Войти через Telegram</h3>' +
      '<p class="body-3">Откройте магазин из бота. Ваш Telegram станет аккаунтом покупателя: корзина и заказы будут доступны только вам.</p>' +
      (accountError ? '<p role="alert">' + escape(accountError) + '</p>' : '') +
      '<a class="button primary" href="https://t.me/korzinkashop_bot">Открыть Telegram-бота</a>' +
      (telegram?.initData ? '<button class="button secondary" type="button" data-refresh-account>Повторить вход</button>' : '') + '</div>';
    return;
  }
  const name = [account.firstName, account.lastName].filter(Boolean).join(" ") || "Пользователь Telegram";
  const canDeliver = account.roles.includes("courier");
  content.innerHTML = '<div class="panel account-panel"><h3 class="title-2 account-meta">' + escape(name) + '</h3>' +
    (account.username ? '<p class="account-meta muted">@' + escape(account.username) + '</p>' : '') +
    '<p class="workspace-state">Вход через Telegram · ' + (workspace === "courier" ? 'Режим курьера' : 'Режим покупателя') + '</p>' +
    (accountError ? '<p role="alert">' + escape(accountError) + '</p>' : '') +
    '<button class="button ' + (workspace === "customer" ? 'primary' : 'secondary') + '" type="button" data-workspace="customer">Магазин покупателя</button>' +
    (canDeliver ? '<button class="button ' + (workspace === "courier" ? 'primary' : 'secondary') + '" type="button" data-workspace="courier">Кабинет курьера</button>' :
      '<p class="body-3">Чтобы работать курьером, попросите владельца магазина добавить вас в «Курьерский чат».</p>') +
    (account.courierAccessError ? '<p role="alert">' + escape(account.courierAccessError) + '</p>' : '') +
    '<button class="text-button" type="button" data-refresh-account' + (accountLoading ? ' disabled' : '') + '>' +
    (accountLoading ? 'Проверяем доступ…' : 'Проверить доступ') + '</button>' +
    (workspace === "customer" ? '<button class="text-button" type="button" data-view="reviews">Оставить отзыв о магазине</button>' : '') + '</div>';
}

async function refreshAccount() {
  if (accountLoading || paying || courierBusy) return;
  accountLoading = true;
  accountError = "";
  renderProfile();
  try {
    const result = await api("/api/me");
    account = result.account;
    const submit = $("#checkout-form button[type=submit]");
    if (submit && !paying) submit.textContent = checkoutAction();
    const changed = bindAccountStorage(account.id);
    if (view === "reviews") renderReview();
    if (workspace === "courier" && !account.roles.includes("courier")) {
      setWorkspace("customer");
      setView("profile");
    } else if (changed && saved.workspace === "courier" && account.roles.includes("courier")) {
      setWorkspace("courier");
    }
    save();
  } catch (error) {
    accountError = error.message;
    if (error.status === 401) {
      account = null;
      courierEpoch++;
      courierData.available = [];
      courierData.mine = [];
      if (workspace === "courier") {
        workspace = "customer";
        setView("profile");
      }
    }
  } finally {
    accountLoading = false;
    renderProfile();
    syncNavigation();
  }
}

function setWorkspace(next) {
  if (paying || courierBusy || !["customer", "courier"].includes(next)) return;
  if (next === "courier" && !account?.roles.includes("courier")) return;
  workspace = next;
  save();
  syncNavigation();
  const target = next === "courier" ? "courier" : "shop";
  if (view === target && target === "courier") refreshCourier();
  else setView(target);
  announce(next === "courier" ? "Открыт кабинет курьера" : "Открыт магазин покупателя");
}

function syncNavigation() {
  $("#customer-nav").hidden = workspace === "courier";
  $("#courier-nav").hidden = workspace !== "courier";
  for (const button of document.querySelectorAll('#courier-nav button')) {
    const selected = view === "profile" ? button.dataset.view === "profile" :
      view === "courier" && button.dataset.courierNav === courierScope;
    if (selected) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
}

function chooseCourierScope(scope) {
  if (courierBusy || !["available", "mine"].includes(scope) || workspace !== "courier") return;
  courierScope = scope;
  document.querySelectorAll('input[name="courier-scope"]').forEach(input => { input.checked = input.value === scope; });
  $("#courier-notice").textContent = "";
  if (view !== "courier") setView("courier");
  else { renderCourier(); refreshCourier(); }
  syncNavigation();
}

function renderCourier() {
  const list = $("#courier-orders");
  const error = courierErrors[courierScope];
  if (!account?.roles.includes("courier")) {
    list.innerHTML = '<p class="message" role="alert">' + escape(error || "Доступ курьера нужно подтвердить в аккаунте.") +
      '</p><button class="button secondary" type="button" data-view="profile">Перейти в аккаунт</button>';
    return;
  }
  const data = courierData[courierScope];
  if (!courierLoaded[courierScope] && !error) {
    list.innerHTML = '<p class="message" role="status">Загружаем заказы…</p>';
    return;
  }
  const notice = error ? '<p class="message" role="alert">' + escape(error) +
    (data.length ? ' Статусы могут быть устаревшими.' : '') + '</p>' : '';
  list.innerHTML = notice + (data.length ? data.map(order => {
    const customer = order.customer || {};
    const status = order.status === "completed" ? (order.mode === "pickup" ? "Заказ выдан" : "Заказ доставлен") :
      order.status === "accepted" ? "Принят вами" : "Ожидает курьера";
    return '<article class="panel order-card courier-card"><h3>Заказ № ' + escape(order.id) + '</h3>' +
      '<p class="muted order-detail">' + date.format(order.date) + ' · ' + status + '</p>' +
      '<p class="order-detail">Покупатель: ' + escape(customer.name || "Покупатель") + '</p>' +
      '<ul>' + order.items.map(item => '<li>' + escape(item.name) + ' × ' + item.quantity + '</li>').join('') + '</ul>' +
      '<p class="order-detail">' + escape(order.fulfillment) + (order.address ? ' · ' + escape(order.address) : '') + '</p>' +
      '<p class="order-detail"><strong>' + money(order.amount) + '</strong> · ' + (order.paymentStatus === "test_paid" ? "тестовая оплата" : "не оплачен") + '</p>' +
      (order.status === "sent" ? '<button class="button primary" type="button" data-courier-accept="' + escape(order.id) + '">Принять заказ</button>' :
        order.status === "accepted" ? '<button class="button primary" type="button" data-courier-complete="' + escape(order.id) + '">' +
          (order.mode === "pickup" ? 'Заказ выдан' : 'Заказ доставлен') + '</button>' : '') + '</article>';
  }).join('') : error ? '' : '<p class="message">' + (courierScope === "available" ?
    'Свободных заказов пока нет. Новые появятся здесь автоматически.' : 'У вас пока нет доставок. Примите заказ в разделе «Доступные».') + '</p>') +
    '<button class="button secondary more" type="button" data-refresh-courier>Обновить заказы</button>';
}

function refreshCourier() {
  const scope = courierScope;
  if (!account?.roles.includes("courier")) { renderCourier(); return Promise.resolve(); }
  if (courierRequests[scope]) return courierRequests[scope];
  const epoch = courierEpoch;
  courierRequests[scope] = (async () => {
    try {
      const result = await api("/api/courier/orders?scope=" + scope);
      if (epoch !== courierEpoch) return;
      courierData[scope] = result.orders;
      courierLoaded[scope] = true;
      courierErrors[scope] = "";
    } catch (error) {
      if (epoch !== courierEpoch) return;
      courierErrors[scope] = error.message;
      if (error.status === 403 || error.status === 401) {
        courierData.available = [];
        courierData.mine = [];
        account.roles = ["customer"];
      }
    } finally {
      courierRequests[scope] = null;
      if (view === "courier" && !courierBusy) renderCourier();
    }
  })();
  return courierRequests[scope];
}

async function courierAction(id, action) {
  if (courierBusy || !account?.roles.includes("courier")) return;
  courierBusy = true;
  const notice = $("#courier-notice");
  notice.textContent = action === "accept" ? "Принимаем заказ…" : "Сохраняем статус…";
  for (const button of document.querySelectorAll('#courier-orders button')) button.disabled = true;
  try {
    await api("/api/courier/orders/" + encodeURIComponent(id) + "/" + action, {method: "POST", body: "{}"});
    courierEpoch++;
    courierData.available = courierData.available.filter(order => order.id !== id);
    await Promise.all(Object.values(courierRequests).filter(Boolean));
    if (action === "accept") {
      courierScope = "mine";
      document.querySelector('input[name="courier-scope"][value="mine"]').checked = true;
    }
    await refreshCourier();
    notice.textContent = action === "accept" ? "Заказ № " + id + " принят. Он в ваших доставках." : "Заказ № " + id + " завершён.";
    telegram?.HapticFeedback?.notificationOccurred("success");
  } catch (error) {
    notice.textContent = error.message;
    if (error.status === 403 || error.status === 401) {
      courierData.available = [];
      courierData.mine = [];
      account.roles = ["customer"];
      courierErrors[courierScope] = error.message;
    } else if (error.status === 409 || error.status === 404) {
      await refreshCourier();
    }
  } finally {
    courierBusy = false;
    renderCourier();
    syncNavigation();
    notice.focus({preventScroll: true});
  }
}

$(".queue-filter").addEventListener("change", event => {
  if (courierBusy) {
    event.target.checked = false;
    document.querySelector('input[name="courier-scope"][value="' + courierScope + '"]').checked = true;
    return;
  }
  chooseCourierScope(event.target.value);
});

function setView(next) {
  if (paying || courierBusy) return;
  if (next === "courier" && (workspace !== "courier" || !account?.roles.includes("courier"))) return;
  if (["shop", "orders", "reviews"].includes(next) && workspace === "courier") return;
  if (cartDialog.open) cartDialog.close();
  if (view === next) return;
  view = next;
  document.documentElement.dataset.view = view;
  syncTelegramColors();
  for (const name of ["shop", "orders", "reviews", "profile", "courier"]) {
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
  if (view === "profile") renderProfile();
  if (view === "courier") { renderCourier(); refreshCourier(); }
  syncNavigation();
  window.scrollTo(0, 0);
  syncBack();
}

document.addEventListener("click", event => {
  const button = event.target.closest("button");
  if (!button || paying || courierBusy) return;
  if (button.dataset.workspace) setWorkspace(button.dataset.workspace);
  if (button.hasAttribute("data-refresh-account")) refreshAccount();
  if (button.hasAttribute("data-refresh-courier")) refreshCourier();
  if (button.dataset.courierNav) chooseCourierScope(button.dataset.courierNav);
  if (button.dataset.courierAccept) courierAction(button.dataset.courierAccept, "accept");
  if (button.dataset.courierComplete) courierAction(button.dataset.courierComplete, "complete");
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
  const home = workspace === "courier" ? "courier" : "shop";
  if (view !== home || document.querySelector("dialog[open]")) back.show();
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
        else setView(workspace === "courier" ? "courier" : "shop");
      });
    }
    syncBack();
    refreshAccount();
    if (view === "orders") refreshOrders();
  };
  script.onerror = () => {
    accountError = "Не удалось подключиться к Telegram. Откройте магазин заново.";
    renderProfile();
    announce(accountError);
  };
  document.head.append(script);
}

updateMode(mode, false);
renderCatalog();
renderTotals();
renderProfile();
syncNavigation();

setInterval(() => {
  if (view === "orders" && !document.hidden && telegram?.initData) refreshOrders();
  if (view === "courier" && !document.hidden && !courierBusy) refreshCourier();
}, 15000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && view === "orders") refreshOrders();
  if (!document.hidden && view === "courier") refreshCourier();
});

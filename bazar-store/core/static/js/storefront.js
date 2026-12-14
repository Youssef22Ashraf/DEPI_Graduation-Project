const CART_STORAGE_KEY = "bazar-cart-v1"
const CHECKOUT_KEY = "bazar-checkout-key-v1"

function readCart() {
  try {
    const value = JSON.parse(sessionStorage.getItem(CART_STORAGE_KEY) || "[]")
    if (!Array.isArray(value)) return []
    return value.filter((item) => Number.isInteger(item.id) && Number.isInteger(item.quantity) && item.id > 0 && item.quantity > 0)
  } catch {
    return []
  }
}

function saveCart(items) {
  try {
    sessionStorage.setItem(CART_STORAGE_KEY, JSON.stringify(items))
  } catch {
    announce("Your browser could not save this cart for the current session.")
  }
  updateCartCount(items)
}

function updateCartCount(items = readCart()) {
  const count = items.reduce((total, item) => total + item.quantity, 0)
  const badge = document.getElementById("cart-count")
  if (badge) {
    badge.textContent = String(count)
    badge.setAttribute("aria-label", `${count} ${count === 1 ? "item" : "items"} in cart`)
  }
}

function announce(message) {
  const status = document.getElementById("status-message")
  if (!status) return
  status.textContent = message
  status.classList.add("is-visible")
  window.clearTimeout(announce.timeout)
  announce.timeout = window.setTimeout(() => status.classList.remove("is-visible"), 3200)
}

async function addBook(id) {
  const response = await fetch(`/api/books/${encodeURIComponent(id)}`)
  const data = await response.json()
  if (!response.ok || !data.book) throw new Error(data.error || "This book is unavailable.")
  if (data.book.quantity < 1) throw new Error("This book is currently out of stock.")
  const items = readCart()
  const existing = items.find((item) => item.id === data.book.id)
  if (existing) existing.quantity = Math.min(50, existing.quantity + 1)
  else items.push({ id: data.book.id, quantity: 1 })
  saveCart(items)
  announce(`${data.book.title} added to your cart.`)
}

function makeElement(tag, className, text) {
  const element = document.createElement(tag)
  if (className) element.className = className
  if (text !== undefined) element.textContent = text
  return element
}

async function renderCart() {
  const container = document.getElementById("cart-lines")
  if (!container) return
  const items = readCart()
  updateCartCount(items)
  const submit = document.getElementById("checkout-submit")
  const subtotalElement = document.getElementById("cart-subtotal")
  if (!items.length) {
    container.replaceChildren(makeElement("p", "empty-state", "Your cart is empty. Browse the collection to add a book."))
    subtotalElement.textContent = "$0.00"
    submit.disabled = true
    return
  }

  container.replaceChildren(makeElement("p", "", "Loading current prices and availability…"))
  try {
    const ids = items.map((item) => item.id).join(",")
    const response = await fetch(`/api/books?ids=${encodeURIComponent(ids)}`)
    const data = await response.json()
    if (!response.ok) throw new Error(data.error || "Could not load the current catalog.")
    const books = new Map(data.books.map((book) => [book.id, book]))
    const fragment = document.createDocumentFragment()
    let subtotal = 0
    for (const item of items) {
      const book = books.get(item.id)
      if (!book) continue
      subtotal += book.price * item.quantity
      const line = makeElement("article", "cart-line")
      const info = makeElement("div")
      info.append(makeElement("h3", "", book.title), makeElement("p", "", `${book.author} · $${book.price.toFixed(2)} each`))
      const quantity = makeElement("div", "quantity-control")
      const decrease = makeElement("button", "", "−")
      decrease.type = "button"
      decrease.dataset.cartAction = "decrease"
      decrease.dataset.bookId = String(book.id)
      decrease.setAttribute("aria-label", `Remove one ${book.title}`)
      const quantityText = makeElement("span", "", String(item.quantity))
      const increase = makeElement("button", "", "+")
      increase.type = "button"
      increase.dataset.cartAction = "increase"
      increase.dataset.bookId = String(book.id)
      increase.setAttribute("aria-label", `Add one ${book.title}`)
      increase.disabled = item.quantity >= 50 || item.quantity >= book.quantity
      decrease.disabled = item.quantity <= 1
      quantity.append(decrease, quantityText, increase)
      const remove = makeElement("button", "remove-item", "Remove")
      remove.type = "button"
      remove.dataset.cartAction = "remove"
      remove.dataset.bookId = String(book.id)
      line.append(info, quantity, remove)
      if (book.quantity < item.quantity) {
        line.append(makeElement("p", "stock-note", `Only ${book.quantity} currently available.`))
      }
      fragment.append(line)
    }
    if (!fragment.childNodes.length) {
      saveCart([])
      return renderCart()
    }
    container.replaceChildren(fragment)
    subtotalElement.textContent = `$${subtotal.toFixed(2)}`
    submit.disabled = false
  } catch (error) {
    container.replaceChildren(makeElement("p", "empty-state", error.message || "Could not load your cart."))
    submit.disabled = true
  }
}

async function submitCheckout(event) {
  event.preventDefault()
  const form = event.currentTarget
  const message = document.getElementById("checkout-message")
  const button = document.getElementById("checkout-submit")
  const items = readCart()
  if (!items.length) {
    message.textContent = "Add at least one book before placing an order."
    return
  }
  const formData = new FormData(form)
  let idempotencyKey = sessionStorage.getItem(CHECKOUT_KEY)
  if (!idempotencyKey) {
    idempotencyKey = crypto.randomUUID()
    sessionStorage.setItem(CHECKOUT_KEY, idempotencyKey)
  }
  button.disabled = true
  message.textContent = "Placing your order…"
  try {
    const response = await fetch("/api/checkout", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        items,
        customer_email: formData.get("customer_email"),
        shipping_address: formData.get("shipping_address"),
        phone_number: formData.get("phone_number"),
        payment_method: formData.get("payment_method"),
        idempotency_key: idempotencyKey,
      }),
    })
    const result = await response.json()
    if (!response.ok) throw new Error(result.error || "Your order could not be placed.")
    saveCart([])
    sessionStorage.removeItem(CHECKOUT_KEY)
    form.reset()
    await renderCart()
    message.textContent = `Order ${result.order_id} is recorded. Total: $${result.total.toFixed(2)}. Payment has not been collected online.`
    message.setAttribute("role", "status")
  } catch (error) {
    message.textContent = error.message || "Checkout is temporarily unavailable. Please try again."
    button.disabled = readCart().length === 0
  }
}

async function loadOrders(event) {
  event.preventDefault()
  const email = document.getElementById("orders-email").value.trim()
  const orderId = document.getElementById("orders-id").value.trim()
  const results = document.getElementById("orders-results")
  results.replaceChildren(makeElement("p", "", "Looking up your order…"))
  try {
    const response = await fetch(`/api/orders?email=${encodeURIComponent(email)}&order_id=${encodeURIComponent(orderId)}`)
    const data = await response.json()
    if (!response.ok) throw new Error(data.error || "Could not load your orders.")
    if (!data.orders.length) {
      results.replaceChildren(makeElement("p", "empty-state", "No order matches that email and order number."))
      return
    }
    const fragment = document.createDocumentFragment()
    for (const order of data.orders) {
      const card = makeElement("details", "order-card")
      const summary = makeElement("summary")
      summary.append(
        makeElement("span", "", order.order_id),
        makeElement("span", "", new Date(order.order_date).toLocaleDateString()),
        makeElement("span", "", `${order.item_count} ${order.item_count === 1 ? "item" : "items"}`),
        makeElement("span", "order-total", `$${order.total_amount.toFixed(2)}`),
      )
      const body = makeElement("div", "order-detail")
      body.append(makeElement("p", "payment-note", "Payment is due offline using the method selected at checkout."))
      card.append(summary, body)
      card.dataset.orderId = order.order_id
      card.dataset.email = email
      card.addEventListener("toggle", () => {
        if (card.open && !card.dataset.loaded) loadOrderDetails(card, body)
      })
      fragment.append(card)
    }
    results.replaceChildren(fragment)
  } catch (error) {
    results.replaceChildren(makeElement("p", "empty-state", error.message || "Could not load your orders."))
  }
}

async function loadOrderDetails(card, body) {
  body.append(makeElement("p", "", "Loading items…"))
  try {
    const url = `/api/orders/${encodeURIComponent(card.dataset.orderId)}?email=${encodeURIComponent(card.dataset.email)}`
    const response = await fetch(url)
    const data = await response.json()
    if (!response.ok) throw new Error(data.error || "Could not load this order.")
    const list = makeElement("ul")
    for (const item of data.items) {
      list.append(makeElement("li", "", `${item.title} × ${item.quantity} — $${item.line_total.toFixed(2)}`))
    }
    body.replaceChildren(
      makeElement("p", "", `Payment preference: ${data.order.payment_method === "cash_on_delivery" ? "Cash on delivery" : "Bank transfer"}`),
      list,
      makeElement("p", "order-total", `Total: $${data.order.total_amount.toFixed(2)}`),
    )
    card.dataset.loaded = "true"
  } catch (error) {
    body.replaceChildren(makeElement("p", "", error.message || "Could not load this order."))
  }
}

document.addEventListener("DOMContentLoaded", () => {
  updateCartCount()
  document.querySelectorAll("[data-add-item]").forEach((button) => {
    button.addEventListener("click", async () => {
      button.disabled = true
      try {
        await addBook(Number(button.dataset.addItem))
      } catch (error) {
        announce(error.message || "Could not add this book.")
      } finally {
        button.disabled = false
      }
    })
  })
  document.getElementById("cart-lines") && renderCart()
  document.getElementById("checkout-form")?.addEventListener("submit", submitCheckout)
  document.getElementById("orders-form")?.addEventListener("submit", loadOrders)
  document.getElementById("cart-lines")?.addEventListener("click", (event) => {
    const button = event.target.closest("[data-cart-action]")
    if (!button) return
    const items = readCart()
    const id = Number(button.dataset.bookId)
    const item = items.find((entry) => entry.id === id)
    if (!item) return
    if (button.dataset.cartAction === "increase") item.quantity += 1
    if (button.dataset.cartAction === "decrease") item.quantity -= 1
    const next = button.dataset.cartAction === "remove" || item.quantity <= 0 ? items.filter((entry) => entry.id !== id) : items
    saveCart(next)
    renderCart()
  })
})

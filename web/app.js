'use strict'
// ボタンはサーバーの設定から並べる。1 回押すごとに番号を作り、同じ番号は 2 回送られない。やり直しは自動ではしない
const panels = document.getElementById('panels')
const status = document.getElementById('status')
let sending = false
let timer = 0
let shown = ''      // いま出している中身。同じなら並べ直さない
let touching = false // 指が触れているあいだは並べ直さない
let offline = false

function say(text, bad = false, keep = false) {
  clearTimeout(timer)
  status.textContent = text
  status.className = bad ? 'bad' : ''
  if (!keep) timer = setTimeout(() => { status.textContent = '' }, bad ? 9000 : 3500)
}

function el(tag, text, cls) {
  const e = document.createElement(tag)
  if (text) e.textContent = text
  if (cls) e.className = cls
  return e
}

// 絵は index.html の symbol。読み上げは文字だけ
function icon(name) {
  const ns = 'http://www.w3.org/2000/svg'
  const svg = document.createElementNS(ns, 'svg')
  svg.setAttribute('class', 'icon')
  svg.setAttribute('aria-hidden', 'true')
  const use = document.createElementNS(ns, 'use')
  use.setAttribute('href', `#i-${name}`)
  svg.append(use)
  return svg
}

function sentAt(iso) {
  const d = new Date(iso)
  const time = `${d.getHours()}:${String(d.getMinutes()).padStart(2, '0')}`
  return d.toDateString() === new Date().toDateString() ? time : `${d.getMonth() + 1}/${d.getDate()} ${time}`
}

function draw(state) {
  const focused = document.activeElement?.dataset?.id
  panels.replaceChildren(...state.panels.map((p) => {
    const section = el('section')
    const head = el('header')
    head.append(el('h2', p.label))
    if (p.last) head.append(el('span', `最後に送った設定 ${p.last.label}（${sentAt(p.last.at)}）`, 'last'))
    const grid = el('div', '', `grid c${p.columns}`)
    for (const b of p.buttons) {
      const button = el('button', '', b.look)
      button.type = 'button'
      button.dataset.id = b.id
      const text = el('div')
      text.append(el('b', b.label))
      if (b.note) text.append(el('span', b.note))
      if (b.icon) button.append(icon(b.icon))
      button.append(text)
      button.addEventListener('click', () => press(b, button))
      grid.append(button)
    }
    section.append(head, grid)
    return section
  }))
  if (focused) panels.querySelector(`[data-id="${CSS.escape(focused)}"]`)?.focus()
}

// 数秒おきに読み、ほかのスマホで押した結果も出す
async function load() {
  try {
    const r = await fetch('/api/state', { cache: 'no-store', signal: AbortSignal.timeout(8000) })
    const j = await r.json()
    if (!j.ok) throw new Error(j.error.message)
    if (offline) { offline = false; say('') }
    const next = JSON.stringify(j)
    if (next !== shown && !sending && !touching) { shown = next; draw(j) }
  } catch (e) {
    if (sending || offline) return
    offline = true
    const cut = e instanceof TypeError || e instanceof SyntaxError || e.name === 'TimeoutError'
    say(cut ? 'つながりません。家の Wi-Fi につながっているか確かめてください' : e.message, true, true)
  }
}

function lock(on, button) {
  sending = on
  for (const b of panels.querySelectorAll('button')) b.setAttribute('aria-disabled', String(on))
  button.classList.toggle('sending', on)
}

async function press(b, button) {
  if (sending) return
  lock(true, button)
  say(`${b.label}: 送信中…`, false, true)
  const id = [...crypto.getRandomValues(new Uint8Array(16))].map((x) => x.toString(16).padStart(2, '0')).join('')
  try {
    const r = await fetch('/api/press', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Kaden': '1' },
      body: JSON.stringify({ button: b.id, press: id, expect: b.note }), signal: AbortSignal.timeout(30000),
    })
    const j = await r.json()
    if (j.ok) say(`${b.label}: ${j.message || '送りました' + (b.note && `（${b.note}）`)}`)
    else say(`${b.label}: ${j.error.message}`, true)
  } catch {
    say(`${b.label}: 送れたか分かりません。家電を見て、動いていなければ、家の Wi-Fi を確かめてもう一度押してください`, true)
  } finally {
    lock(false, button)
    shown = ''
    load()
  }
}

panels.addEventListener('pointerdown', () => { touching = true })
for (const t of ['pointerup', 'pointercancel']) addEventListener(t, () => setTimeout(() => { touching = false }, 400))
load()
setInterval(() => { if (!document.hidden && !sending) load() }, 3000)
document.addEventListener('visibilitychange', () => { if (!document.hidden && !sending) load() })

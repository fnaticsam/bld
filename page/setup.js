// The page of `bld setup`. It shows the state that setup sends and sends back proposals. The yes is given in the terminal.

// Markup. `html` is the only way to make any, and it escapes every value that `html` did not make itself.
class Markup { constructor(text) { this.text = text } }
const ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;', '`': '&#96;' }
const safe = (value) => value instanceof Markup ? value.text
  : Array.isArray(value) ? value.map(safe).join('')
  : value === null || value === undefined || value === false ? ''
  : String(value).replace(/[&<>"'`]/g, (c) => ESCAPES[c])
const html = (parts, ...values) => new Markup(parts.map((part, i) => (i ? safe(values[i - 1]) : '') + part).join(''))

// Pages outside. Nothing else becomes a link.
const DOWNLOAD = 'https://tailscale.com/download', SWITCHES = 'https://login.tailscale.com/admin/dns'
const signInLink = (link) => /^https:\/\/login\.tailscale\.com\/[A-Za-z0-9/_-]+$/.test(link ?? '') ? link : null

const $ = (q, el = document) => el.querySelector(q)
const list = (l) => l.length < 2 ? l.join('') : `${l.slice(0, -1).join(', ')} and ${l.at(-1)}`
const base = (path) => path.split('/').at(-1)
const AGENTS = { claude: 'Claude Code', ultimate: 'Pi Durable', codex: 'Codex', gemini: 'Gemini' }

// `pass` holds the secret and the proof while setup runs. `S` is what the page shows: `S.s` the last state, `S.a` the answers as ticked.
let pass = null, calls = new AbortController()
const S = { s: null, a: null, came: '', names: {}, listed: new Set(), find: '', all: false, files: false, dir: null, ret: '', saw: '', opened: false, held: false, sending: false, slow: false, stuck: null, said: '', end: '' }

// Talking to setup
function forget() {
  pass = null
  sessionStorage.removeItem('secret'); sessionStorage.removeItem('proof')
  calls.abort(); calls = new AbortController()
}
function end(why) {
  forget()
  Object.assign(S, { s: null, a: null, end: why })
  draw()
}
const call = (path, headers, body, signal = calls.signal) => fetch(path, {
  method: body ? 'POST' : 'GET', headers: body ? { ...headers, 'Content-Type': 'application/json' } : headers,
  body: body && JSON.stringify(body), redirect: 'error', cache: 'no-store', credentials: 'omit', signal,
})
// An answer counts only with the proof, which is compared before anything else is read. Without it this page stops for good.
async function ask(path, body, given) {
  const mine = pass
  if (!mine) return
  const late = body ? 0 : setTimeout(() => mine === pass && end('gone'), 10000)
  try {
    const answer = await call(path, { 'X-Bld': mine.secret }, body, given)
    if (mine !== pass) return
    if (answer.headers.get('X-Bld-Proof') !== mine.proof) return end(answer.status === 401 ? 'closed' : 'gone')
    const said = await answer.json()
    return mine === pass ? { ok: answer.ok, said } : undefined
  } catch {
    if (mine === pass && !given?.aborted) end('gone')
  } finally { clearTimeout(late) }
}
async function look() {
  const got = await ask('/state')
  if (got?.ok && take(got.said)) draw()
}
async function send(what, fields = {}) {
  if (S.sending || !pass) return
  const rev = S.s.rev, one = new AbortController(), slow = setTimeout(() => { S.slow = true; draw() }, 400)
  // Nothing is sent twice by itself. `Try again` gives up the wait, and sends once more only when setup has done nothing since.
  const stuck = setTimeout(() => { S.stuck = () => { one.abort(); S.again = () => S.s?.rev === rev && send(what, fields) }; draw() }, 10000)
  S.sending = true; S.said = ''
  calls.signal.addEventListener('abort', () => one.abort())
  await look()
  const got = await ask('/do', { do: what, rev, ...fields }, one.signal), again = S.again
  clearTimeout(slow); clearTimeout(stuck)
  S.sending = S.slow = false; S.stuck = S.again = null
  if (again) return again() || draw()
  if (!got) return draw()
  if (got.ok && what === 'folders') return got.said
  if (got.ok) take(got.said)
  else {
    if (got.said.state) take(got.said.state)
    S.said = got.said.text ?? ''
  }
  draw()
  uncover(S.said)
}
// A refusal names devices by their addresses. On a phone it can lie over the row it speaks of: the first one with a tick then moves above it. The focus stays.
function uncover(said) {
  const words = said.split(/[\s,]+/), row = [...document.querySelectorAll('[data-tick="devices"]:checked')].find((one) => words.includes(one.value))?.closest('.row')
  if (!row) return
  const alert = $('.right>.alert'), up = parseFloat(getComputedStyle(alert).bottom)  // On a wide screen it covers nothing, and this is no number.
  row.style.scrollMarginBottom = `${up ? up + alert.offsetHeight + 12 : 12}px`
  row.scrollIntoView({ block: 'nearest', behavior: 'instant' })
  row.style.scrollMarginBottom = ''
}
// Answers are taken over only when setup has changed them, so a refusal keeps what is ticked.
function take(s) {
  if (S.s && s.rev <= S.s.rev) return false
  const came = JSON.stringify(s.answers), before = S.s?.screen
  if (came !== S.came) {
    S.came = came
    S.a = { projects: [], agents: [], fleet: [], devices: [], allow: true, skills: true, window_starts: false, telemetry: false, ...s.answers }
    S.a.projects.forEach((p) => S.listed.add(p))
  }
  const joined = s.crew?.find((one) => one.is === 'in' && S.s?.crew?.some((old) => old.name === one.name && old.is !== 'in'))
  if (joined) S.saw = joined.name
  if (before !== s.screen) {
    Object.assign(S, { dir: null, opened: false, said: '', saw: '', find: '', held: before === 'install' && ['open', 'crew', 'done'].includes(s.screen) })
    if (s.screen === S.ret) S.ret = ''
  }
  S.s = s
  if (s.ended || s.screen === 'over') forget()
  return true
}
const given = () => ({ ...S.a, agents: S.a.agents.filter(there) })

async function enter() {
  const key = location.hash.slice(1), good = (p) => [p.secret, p.proof].every((x) => /^[\w-]{32,}$/.test(x ?? ''))
  let got = { secret: sessionStorage.getItem('secret'), proof: sessionStorage.getItem('proof') }
  if (key) {
    forget()
    history.replaceState(null, '', location.pathname)
    try {
      const answer = await call('/enter', {}, { key })
      if (!answer.ok) return end('closed')
      got = await answer.json()
    } catch { return end('gone') }
  }
  if (!good(got)) return end('closed')
  pass = { secret: got.secret, proof: got.proof }
  sessionStorage.setItem('secret', pass.secret); sessionStorage.setItem('proof', pass.proof)
  let asking = false
  const again = async () => { if (!asking && pass) { asking = true; await look(); asking = false } }
  setInterval(again, 1000)
  document.addEventListener('visibilitychange', () => document.hidden || again())
  again()
}

// The square for the phone's camera: bytes, level M, up to 106 of them. [bytes of data, blocks, bytes of correction in each block]
const SIZES = [[16, 1, 10], [28, 1, 16], [44, 1, 26], [64, 2, 18], [86, 2, 24], [108, 4, 16]]
const MASKS = [(y, x) => (y + x) % 2, (y) => y % 2, (y, x) => x % 3, (y, x) => (y + x) % 3, (y, x) => (Math.floor(y / 2) + Math.floor(x / 3)) % 2,
  (y, x) => (y * x) % 2 + (y * x) % 3, (y, x) => ((y * x) % 2 + (y * x) % 3) % 2, (y, x) => ((y * x) % 3 + (y + x) % 2) % 2]
function times(a, b) {
  let r = 0
  for (; b; b >>= 1, a = a << 1 ^ (a > 127 ? 285 : 0)) if (b & 1) r ^= a
  return r
}
function correction(data, count) {
  let by = [1], root = 1
  for (let i = 0; i < count; i++, root = times(root, 2)) by = [...by, 0].map((v, k) => v ^ times(by[k - 1] ?? 0, root))
  const rest = [...data, ...Array(count).fill(0)]
  for (let i = 0; i < data.length; i++) { const lead = rest[i]; by.forEach((v, k) => { rest[i + k] ^= times(v, lead) }) }
  return rest.slice(data.length)
}
function codewords(bytes, [room, blocks, fix]) {
  const all = [0x40 | bytes.length >> 4, ...bytes.map((b, i) => ((i ? bytes[i - 1] : bytes.length) & 15) << 4 | b >> 4), (bytes.at(-1) & 15) << 4]
  for (let pad = 0xec; all.length < room; pad ^= 0xec ^ 0x11) all.push(pad)
  const size = room / blocks, parts = Array.from({ length: blocks }, (_, i) => all.slice(i * size, (i + 1) * size)), fixes = parts.map((p) => correction(p, fix))
  const mixed = (rows) => rows[0].flatMap((_, i) => rows.map((row) => row[i]))
  return [...mixed(parts), ...mixed(fixes)]
}
function square(text) {
  const bytes = [...new TextEncoder().encode(text)], v = SIZES.findIndex(([room]) => bytes.length + 2 <= room) + 1
  if (!v || !bytes.length) return null
  const n = v * 4 + 17, words = codewords(bytes, SIZES[v - 1]), fixed = Array.from({ length: n }, () => Array(n).fill(null))
  const ring = (cy, cx, far, dark) => {
    for (let y = -far; y <= far; y++) for (let x = -far; x <= far; x++) if (fixed[cy + y]?.[cx + x] !== undefined) fixed[cy + y][cx + x] = dark(Math.max(Math.abs(y), Math.abs(x)))
  }
  for (const [y, x] of [[3, 3], [3, n - 4], [n - 4, 3]]) ring(y, x, 4, (d) => d !== 2 && d !== 4)
  if (v > 1) ring(n - 7, n - 7, 2, (d) => d !== 1)
  for (let i = 8; i < n - 8; i++) fixed[6][i] = fixed[i][6] = i % 2 === 0
  const marks = (to, mask, blank) => {
    let rest = mask << 10
    for (let i = 4; i >= 0; i--) if (rest >> (i + 10) & 1) rest ^= 0x537 << i
    const bits = (mask << 10 | rest) ^ 0x5412
    for (let i = 0; i < 15; i++) {
      const on = !blank && (bits >> i & 1) === 1
      to[i < 6 ? i : i < 8 ? i + 1 : n - 15 + i][8] = on
      to[8][i < 8 ? n - 1 - i : i < 9 ? 7 : 14 - i] = on
    }
    to[n - 8][8] = !blank
  }
  marks(fixed, 0, true)
  const made = (mask, blank) => {
    const to = fixed.map((row) => [...row])
    marks(to, mask, blank)
    let bit = 0
    for (let right = n - 1, up = true; right > 0; right -= 2, up = !up) {
      if (right === 6) right--
      for (let i = 0; i < n; i++) for (const x of [right, right - 1]) {
        const y = up ? n - 1 - i : i
        if (to[y][x] !== null) continue
        to[y][x] = (words[bit >> 3] >> (7 - (bit & 7)) & 1) === 1 !== (MASKS[mask](y, x) === 0)
        bit++
      }
    }
    return to
  }
  const tried = MASKS.map((_, mask) => unrest(made(mask, true)))
  return made(tried.indexOf(Math.min(...tried)), false)
}
// How hard a pattern is to read. The one with the smallest number is taken.
function unrest(m) {
  const n = m.length, finder = [true, false, true, true, true, false, true]
  let lost = 0, dark = 0
  for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) {
    let same = -1
    for (let r = -1; r <= 1; r++) for (let c = -1; c <= 1; c++) if (m[y + r]?.[x + c] === m[y][x]) same++
    if (same > 5) lost += same - 2
    if (m[y][x]) dark++
    if (y < n - 1 && x < n - 1 && m[y][x] === m[y + 1][x] && m[y][x] === m[y][x + 1] && m[y][x] === m[y + 1][x + 1]) lost += 3
    if (finder.every((on, i) => m[y][x + i] === on)) lost += 40
    if (finder.every((on, i) => m[y + i]?.[x] === on)) lost += 40
  }
  return lost + Math.abs(100 * dark / n / n - 50) * 2
}
function qr(address) {
  const m = square(address)
  if (!m) return null
  const n = m.length, path = m.flatMap((row, y) => row.map((on, x) => on ? `M${x} ${y}h1v1h-1z` : '')).join('')
  return html`<div class="qr"><svg viewBox="-3 -3 ${n + 6} ${n + 6}" shape-rendering="crispEdges" role="img" aria-label="Square code for ${address}"><path fill="#fff" d="M-3-3h${n + 6}v${n + 6}h-${n + 6}z"/><path fill="#14110f" d="${path}"/></svg></div>`
}

// Pieces
const icon = (d) => html`<svg class="ic" viewBox="0 0 20 20" aria-hidden="true"><path d="${d}"/></svg>`
const FIND = icon('M9 3a6 6 0 1 1 0 12A6 6 0 0 1 9 3zM13.5 13.5 17 17'), LOAD = icon('M10 3v10M6 9.5l4 4 4-4M4 17h12'), POWER = icon('M10 3v7M6 5.5a6 6 0 1 0 8 0'), KEEP = icon('M10 2.5l6 2.3v4.7c0 4-2.6 6.6-6 8-3.4-1.4-6-4-6-8V4.8z')
const face = (cls = '', color = '#fff') => html`<i class="face ${cls}" style="--c:${color}"></i>`
const BOSS = html`<svg class="boss" viewBox="220 252 584 520"><rect class="h1" x="220" y="528" width="276" height="244" rx="60"/><rect class="h2" x="528" y="528" width="276" height="244" rx="60"/><ellipse cx="307" cy="642" rx="21" ry="29"/><ellipse cx="409" cy="642" rx="21" ry="29"/><ellipse cx="615" cy="642" rx="21" ry="29"/><ellipse cx="717" cy="642" rx="21" ry="29"/><g class="hi"><rect class="chief" x="374" y="252" width="276" height="244" rx="60"/><g class="ey"><ellipse cx="461" cy="366" rx="21" ry="29"/><ellipse cx="563" cy="366" rx="21" ry="29"/></g></g></svg>`
const MARK = html`<svg class="mk" viewBox="220 252 584 520"><rect class="h1" x="220" y="528" width="276" height="244" rx="60"/><rect class="h2" x="528" y="528" width="276" height="244" rx="60"/><rect class="chief" x="374" y="252" width="276" height="244" rx="60"/></svg>`
// Every computer is a boat. The flag is on this one, because it has the window.
const sea = (names, open) => html`<div class="fleet" style="--n:${Math.min(names.length, 4) + 1 + (open ? 1 : 0)}">${[S.s.computer, ...names.slice(0, 4)].map((n, i) => html`<span class="ship ${n === S.saw && 'sail'}" style="--i:${i}">${!i && html`<em class="flag"></em>`}${face('wide')}<b>${names.length < 3 && n}</b></span>`)}${open && html`<span class="ship ghost"><i class="dash"></i></span>`}</div><i class="sea"></i>`
const DASH = html`<i class="dash"></i>`, LOOK = html`${face('look')}<em class="ask up">!</em>`
const link = (awake) => html`${face('wide')}<span class="wire ${awake ? '' : 'cut'}"><i></i></span>${face(`tall ${awake ? '' : 'sleep'}`)}`
const crowd = (names) => names.length ? html`<div class="crowd" style="--n:${Math.min(names.length, 8)}">${names.slice(0, 8).map((n, i) => html`<span class="${n === S.saw ? 'pop' : ''}" style="--i:${i}">${names.length < 5 && html`<b>${n}</b>`}${face()}</span>`)}</div>` : DASH
const cmd = (c) => c && html`<div class="cmd"><code>${c}</code><button type="button" data-do="copy" data-v="${c}">Copy</button></div>`
const under = (label, act, v = '') => html`<button type="button" class="under" data-do="${act}" data-v="${v}" data-k="${act}-${v}">${label}</button>`
const again = html`<div class="links">${under('Look again', 'look')}</div>`
const tick = (key, value, title, small = '', { end = '', off = false, more = '', on = key === 'flag' ? S.a[value] : S.a[key].includes(value) } = {}) => html`<li><label class="row ${off && 'no'}"><input type="checkbox" data-k="${key}-${value}" data-tick="${key}" value="${value}" ${!off && on && html`checked`} ${off && html`disabled`}><span><b>${title}</b>${small}</span><span class="end">${end}</span></label>${more}</li>`
const small = (text, cls = '') => html`<small class="${cls}">${text}</small>`
const ok = (title, more) => html`<li><div class="row no"><i class="job ok"></i><span><b class="on">${title}</b>${more && small(more)}</span></div></li>`
const steps = (rows, cls = 'big') => html`<ol class="steps ${cls}">${rows.filter(Boolean).map((r) => html`<li><span>${r}</span></li>`)}</ol>`
const box = (lines, last = '', where = 'your terminal window') => html`<figure class="standin"><pre class="term">${lines.join('\n')}${last && html`${lines.length ? '\n\n' : ''}${last}`}</pre><figcaption>This is in ${where}</figcaption></figure>`
const terminal = (last) => box(S.s.terminal?.lines ?? [], last)
const SSH = 'bld uses your ssh for this. Where it works already, bld adds no login. Where you switch it on for bld, that is a full login, on a Mac perhaps from every network it is in.'
const PROOF = 'The system now asks for this computer’s password. bld never sees it.'

// What the phone shows: a picture, hidden from screen readers, because the steps say the same
function phone(shows, inside = null, words = 'What your phone shows') {
  const lane = S.s.lane, green = 'var(--green)'
  const option = (title, more) => html`<div class="opt ${shows === 'answered' && lane.answer === title && 'picked'}">${title}<small>${more}</small></div>`
  inside ??= shows === 'home' ? html`<div class="home"><div class="icon"><span>${MARK}</span>bld</div></div>`
    : shows === 'pair' ? html`<div class="pairing">${MARK}<h2>Pair this device</h2><p>Enter the code from your computer’s terminal</p><div class="field"></div><div class="send">Pair</div></div>`
    : html`<div class="inbox"><div class="bartop">Inbox</div><div class="in">${shows === 'asks' ? html`<div class="from">${face('', green)}${lane.name}</div><h2>Tomatoes or beans?</h2>${option('Tomatoes', 'They need the warm wall.')}${option('Beans', 'They grow anywhere.')}<div class="send">Send</div>`
      : html`<div class="empty">${face(shows === 'answered' ? '' : 'sleep', green)}${shows === 'answered' ? `Sent to ${lane.name}` : 'No questions'}</div>`}</div></div>`
  return html`<figure class="standin" aria-hidden="true"><div class="phone">${inside}</div><figcaption>${words}</figcaption></figure>`
}

// What is there
const there = (id) => S.s.agents?.find((a) => a.id === id)?.there !== false
const noCodex = 'Codex is not installed, so you can continue without it.'
const has = (id) => S.a.agents.includes(id) && there(id)
const project = (path) => S.s.projects?.find((p) => p.path === path) ?? S.names[path] ?? { path, name: base(path), short: path }
const device = (id) => S.s.devices?.find((d) => d.id === id)?.name ?? id
const mate = (id) => S.a.fleet.find((one) => one.id === id)
const SYSTEMS = { macos: 'Mac', linux: 'Linux', windows: 'Windows' }
const DEVICE_SYSTEMS = { ...SYSTEMS, ios: 'iPhone or iPad', android: 'Android' }
const deviceLabel = (d) => {
  const system = d.system.toLowerCase()
  return `${d.name} (${Object.hasOwn(DEVICE_SYSTEMS, system) ? DEVICE_SYSTEMS[system] : 'kind unknown'})`
}
const isPhone = (d) => ['ios', 'android'].includes(d.system.toLowerCase())
const warning = (d) => isPhone(d) ? '' : small(['macos', 'windows'].includes(d.system.toLowerCase()) ? 'Only if no agents run there' : 'If agents run there, never. A program there could open bld in your name', 'warn')
function when(seconds) {
  if (!seconds) return ''
  const then = new Date(seconds * 1000), now = new Date(), day = (d) => Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / 864e5, ago = day(now) - day(then)
  const says = (form) => then.toLocaleDateString('en-GB', form)
  return ago < 1 ? 'today' : ago < 2 ? 'yesterday' : ago < 7 ? says({ weekday: 'long' }) : ago < 14 ? 'last week' : ago < 330 ? `in ${says({ month: 'long' })}` : `in ${says({ year: 'numeric' })}`
}
const answers = (a) => [
  ['projects', 'Projects', list(a.projects.map((p) => project(p).name)) || 'None'],
  ['agents', 'Agents', list(a.agents.map((x) => AGENTS[x])) || 'None'],
  ['fleet', 'Computers', a.fleet.length ? list([S.s.computer, ...a.fleet.map((one) => one.ssh)]) : 'Just this one'],
  ['phone', 'May open bld', list(a.devices.map(device)) || 'No device yet'],
  ['extras', 'Extras', list([a.allow && a.agents.includes('claude') && 'Messages without asking', a.skills && 'three starter skills', a.window_starts && 'Lane starts from your phone', a.telemetry && 'Show Telemetry'].filter(Boolean)) || 'None'],
]
const rowsOf = (rows) => html`<ul class="rows">${rows.map(([to, k, v]) => html`<li><button type="button" class="row pickone go" data-do="edit" data-v="${to}" data-k="e-${to}"><span><small>${k}</small><b>${v}</b></span></button></li>`)}</ul>`
const next = (to, label = 'Continue') => S.ret ? { label: 'Done', act: 'done' } : { label, act: 'go', v: to }
const back = (to) => S.ret ? '' : to
const skip = under('Skip', 'skip')
const COUNT = ['Nothing is', 'One thing is', 'Two things are', 'Three things are', 'Four things are', 'Five things are', 'Six things are']

// Screens. step: how far the walker in the header has come, from 1 to 10. c: the colour. t: the title of the tab.
const SCREENS = {
  tailscale() {
    const { is, login, link: address, command } = S.s.tailscale ?? {}, mac = S.s.mac, all = { step: 1, c: 'blue', t: 'Tailscale', art: link(false), wait: 'Waiting for Tailscale' }
    const road = 'It is the private road between this computer and your phone. The free account is enough.', page = signInLink(address)
    if (!is) return { ...all, h: 'Looking for Tailscale.', p: road, wait: 'Looking for Tailscale' }
    if (is === 'on') return { ...all, id: 'on', h: 'Tailscale is ready.', p: 'The devices you choose can open bld through it.', art: link(true), work: html`<ul class="rows">${ok('Signed in', login)}${ok('Private https is on')}</ul>`, main: next('projects') }
    if (is === 'missing') return { ...all, id: is, t: 'Tailscale is missing', h: 'Get Tailscale first.', p: road, art: html`${face('wide')}${DASH}`, wait: 'Looking for Tailscale',
      work: html`${steps([mac ? 'Install the Tailscale app on this Mac.' : 'Install Tailscale on this computer.', mac ? 'Open it and sign in.' : html`Sign in.${cmd(command)}`, 'Come back here.'])}${again}`, main: { label: 'Open Tailscale’s download page', href: DOWNLOAD } }
    if (is === 'https') return { ...all, id: is, t: 'Private https is off', h: 'Two switches in Tailscale.', p: 'Without them your phone cannot open bld.',
      work: html`${steps([html`Switch on <b>MagicDNS</b>.`, html`Below it, switch on <b>HTTPS Certificates</b>.`, 'Come back here.'])}${again}`, main: { label: 'Open Tailscale’s settings', href: SWITCHES } }
    return { ...all, id: is, h: 'Sign in to Tailscale.', p: road,
      work: html`${steps([!page && !mac && html`Run this in a second terminal.${cmd(command)}`, 'Sign in on Tailscale’s own page. Use the account your phone will use.', 'Come back here.'])}${again}`,
      main: page ? { label: 'Open Tailscale’s sign-in', href: page } : mac ? { label: 'Open Tailscale', act: 'signin' } : null }
  },

  projects() {
    if (S.dir) return folder()
    const found = S.s.projects, paths = found?.map((p) => p.path) ?? [], own = [...S.listed].filter((p) => !paths.includes(p))
    const q = S.find.trim().toLowerCase(), hit = [...own.map(project), ...found ?? []].filter((p) => `${p.name} ${p.short}`.toLowerCase().includes(q))
    const shown = q || S.all ? hit : hit.filter((p, i) => i < 5 + own.length || S.listed.has(p.path))
    return { step: 2, c: 'green', t: 'Projects', h: 'Which projects?', p: 'Your agents work in these folders. Each can become a lane.', art: crowd(S.a.projects.map((p) => project(p).name)),
      work: html`<label class="find">${FIND}<input type="search" placeholder="Search" aria-label="Search projects" data-find data-k="find" value="${S.find}"></label>
        <ul class="rows">${shown.map((p) => tick('projects', p.path, p.name, small(p.short), { end: own.includes(p.path) ? 'added' : when(p.used) }))}</ul>
        ${!hit.length && html`<p class="none">${!found ? 'Looking for your projects' : q ? 'No project of that name here.' : 'No project found. Choose its folder.'}</p>`}
        <div class="links">${hit.length > shown.length && under(`Show ${hit.length - shown.length} more`, 'all')}${under('Choose another folder', 'folder')}</div>`,
      main: { ...next('agents'), off: !S.a.projects.length }, note: S.a.projects.length ? '' : 'Choose at least one', back: back('tailscale') }
  },

  agents() {
    const missing = S.s.agents?.filter((a) => !a.there) ?? [], none = missing.length > 1
    return { step: 3, c: 'pink', t: 'Agents', h: 'Which agents?', p: 'Pi Durable agents come with bld. Your agents’ logins and chats stay as they are.',
      art: html`${has('claude') ? face(S.saw === 'claude' ? 'pop' : '') : DASH}${has('ultimate') ? face(`pale ${S.saw === 'ultimate' ? 'pop' : ''}`, '#7341ce') : DASH}`,
      work: html`${S.s.agents ? html`<ul class="rows">${S.s.agents.map((a) => a.there ? tick('agents', a.id, AGENTS[a.id], a.id === 'gemini' ? small('Local lanes only. Hooks show the chat and state and pass on messages. Give permission in Gemini.') : '') : tick('agents', a.id, AGENTS[a.id], small(a.id === 'codex' ? noCodex : none ? 'Not installed' : 'Not installed. You can do without it'), { off: true }))}</ul>` : html`<p class="none">Looking for your agents</p>`}
        ${missing.some((a) => a.command) && html`<p class="text">To get ${missing.length > 1 ? 'one' : 'it'}, run this in a second terminal:</p>${missing.map((a) => cmd(a.command))}`}${missing.length > 0 && again}`,
      main: { ...next('fleet'), off: !S.a.agents.some(there) }, note: S.a.agents.some(there) ? '' : 'Choose at least one', back: back('projects') }
  },

  fleet() {
    const all = S.s.computers, away = S.a.fleet.filter((one) => !all?.some((c) => c.id === one.id)), some = S.a.fleet.length
    const row = (id, name, system) => {
      const one = mate(id), off = system.toLowerCase() === 'windows'
      return tick('fleet', id, name, small(off ? 'Windows. bld does not run there' : SYSTEMS[system.toLowerCase()] ?? system), { off, on: !!one, more: one && !off && html`<label class="ssh"><span>Its name in your ssh</span><input type="text" value="${one.ssh}" data-ssh="${id}" data-k="ssh-${id}" autocapitalize="none" autocomplete="off" spellcheck="false"></label>` })
    }
    return { step: 4, c: 'blue', t: 'Do you have a fleet?', h: 'Do you have a fleet?', p: 'Other computers where your agents work, too.', art: sea(S.a.fleet.map((one) => one.ssh), !some),
      work: html`${all?.length || away.length ? html`<ul class="rows">${(all ?? []).map((c) => row(c.id, c.name, c.system))}${away.map((one) => row(one.id, one.ssh, 'Not in your network now'))}</ul>` : html`<p class="none">${all ? 'Tailscale shows no other computer of yours. One can come in later.' : 'Looking for your computers'}</p>${all && again}`}
        ${some > 0 && html`<p class="lead">One bld for all. This computer shows what the others do.</p><p class="text">You bring ${some === 1 ? 'it' : 'them'} in at the end, with one line each.</p><p class="text fine">${SSH}</p>`}`,
      main: next('phone', some ? 'Continue' : 'No, just this one'), back: back('agents') }
  },

  phone() {
    const all = S.s.devices?.slice().sort((a, b) => Number(isPhone(b)) - Number(isPhone(a)))
    const away = S.a.devices.filter((id) => !all?.some((d) => d.id === id)), login = S.s.tailscale?.login
    const join = html`${steps([html`On your phone, get the <b>Tailscale</b> app.`, login ? html`Sign in as <b>${login}</b>.` : 'Sign in with the same account.', 'Switch it on.'], all?.length ? '' : 'big')}${again}`
    const on = { step: 5, c: 'yellow', main: next('extras', S.a.devices.length ? 'Continue' : 'Continue without a phone'), back: back('fleet') }
    if (all && !all.length && !away.length) return { ...on, id: 'none', t: 'No phone yet', h: 'No phone here yet.', p: 'It joins your network through the Tailscale app.', art: html`${face('wide')}<span class="wire cut"></span>${DASH}`, work: join }
    return { ...on, t: 'Phone', h: 'Which is your phone?', p: 'Only what you tick here can open bld.', art: link(S.a.devices.length > 0),
      work: all ? html`<ul class="rows">${all.map((d) => mate(d.id) ? tick('devices', d.id, deviceLabel(d), small('In your fleet. Agents run there, so never'), { off: true }) : tick('devices', d.id, deviceLabel(d), warning(d)))}${away.map((id) => tick('devices', id, id, small('Not in your network now')))}${tick('devices', 'this', S.s.computer, small('This computer. Agents run here, so never'), { off: true })}</ul>
        ${!all.some(isPhone) && html`<details><summary>Your phone is not here?</summary>${join}</details>`}` : html`<p class="none">Looking for your devices</p>` }
  },

  extras() {
    const { allow, skills } = S.a
    return { step: 6, c: 'lilac', t: 'Extras', h: 'Choose your extras.', p: 'You can change these later.',
      art: html`${face(skills ? '' : 'sleep')}${skills && html`<em class="ask up">?</em>`}${face('sleep')}${face(skills ? '' : 'sleep')}${skills && html`<i class="pinm"></i>`}`,
      work: html`<ul class="rows">${has('claude') && tick('flag', 'allow', 'Let lanes write to each other and ask you', small(allow ? 'Claude Code may send, read, reply, ask, withdraw and verify through bld' : 'Then each message waits for your yes in the terminal'))}
        ${tick('flag', 'skills', 'Add three starter skills', '', { more: html`<ul class="skills ${!skills && 'off'}"><li><b>Grill Me</b> asks the few questions that decide a build.</li><li><b>Quiet UI</b> makes screens calmer and keeps their colour.</li><li><b>Feedback</b> pins comments on a clickable prototype.</li></ul>` })}
        ${tick('flag', 'window_starts', 'Let an admitted phone start agents in the project folders chosen here.', '')}
        ${tick('flag', 'telemetry', 'Show Telemetry', small('Counts tokens, code and changes. To do that, it reads your agents’ chats on this computer. It keeps numbers, project names and one-way hashes, no chat text, and nothing is sent away'))}</ul>`,
      main: S.ret ? next() : { label: 'Continue', act: 'plan' }, back: back('phone') }
  },

  changes() {
    const plan = S.s.plan, old = S.s.again && S.s.saved && answers(S.s.saved), busy = S.s.terminal?.waits === 'cancel'
    const groups = [...new Set(plan?.rows.map((r) => r.group))]
    const hooks = plan?.rows.find((r) => r.group === 'Gemini')
    return { step: 7, c: 'blue', t: 'What will change', h: 'This will change.', p: html`Nothing is written yet. Later, <code>bld undo</code> puts your files back.`, art: BOSS,
      work: html`${rowsOf(answers(S.a).filter((row, i) => !old || row[2] !== old[i][2]))}
        <ul class="know">${plan?.download && html`<li>${LOAD}<span>Downloads about 700 MB.</span></li>`}${!S.s.again && html`<li>${POWER}<span>Starts by itself when ${S.s.mac ? 'you log in' : 'the computer starts'}.</span></li>`}<li>${KEEP}<span>Your agents’ chats and logins stay as they are.</span></li></ul>
        ${hooks && !S.files && html`<div class="files"><h2>Gemini</h2><ul><li><code>${hooks.path}</code>${hooks.what}</li></ul></div>`}
        ${plan && html`<div class="links"><button type="button" class="under" data-do="files" data-k="files" aria-expanded="${String(S.files)}">${S.files ? 'Hide' : 'Show'} ${plan.rows.length === 1 ? 'the one change' : `all ${plan.rows.length} changes`}</button></div>`}
        ${plan && S.files && html`<div class="files">${groups.map((g) => html`<h2>${g}</h2><ul>${plan.rows.filter((r) => r.group === g).map((r) => html`<li><code>${r.path}</code>${r.what}${r.text && html`<details><summary>Show its text</summary><pre>${r.text}</pre></details>`}</li>`)}</ul>`)}</div>`}`,
      main: plan ? { label: 'Make these changes', act: 'make', off: busy } : null, wait: 'Reading your files', back: S.s.again ? 'again' : 'extras',
      alert: busy && 'Press Ctrl-C in your terminal: it still asks for the last plan.' }
  },

  password() {
    const { waits, unknown, lines = [] } = S.s.terminal ?? {}, ends = waits === 'lanes', more = waits === 'changed' || S.s.screen === 'install', end = S.s.mac ? 'may end' : 'end'
    const blind = unknown && html`${lines.length > 0 && `These lanes ${end} when the window starts again. `}bld cannot tell which ${lines.length > 0 ? 'other ' : ''}lanes run in the window: ${unknown}. A lane that was started from inside the window ${S.s.mac ? 'may end' : 'ends'} when it starts again. Type y there to go on anyway, or n to leave the window as it is.`
    return { step: 7, c: 'orange', t: 'Your yes, in the terminal', h: 'Now your terminal.', art: LOOK, wait: 'Waiting for your terminal',
      p: ends && blind ? blind : ends ? `These lanes ${end} when the window starts again. Type y there to end them and go on, or n to keep them.` : more ? 'It asks once more. Type y there to go on.' : waits === 'yes' ? 'Type y there. This computer asks for no password, so an agent here could do that too.' : 'Type this computer’s password there, never on a page. Without this password nobody can say yes here.',
      work: html`<div class="mid">${terminal(waits === 'password' ? PROOF : ends && (unknown ? 'Go on anyway? (y/n)' : 'End these lanes? (y/n)'))}</div>`, act: !more && under('Back', 'back') }
  },

  install() {
    const s = S.s, jobs = s.jobs, trouble = s.trouble, done = jobs.length > 0 && jobs.every((j) => j.is === 'ok'), at = jobs.find((j) => j.is === 'now' || j.is === 'bad')
    if (['changed', 'lanes'].includes(s.terminal?.waits)) return SCREENS.password()
    const name = { fetch: 'Fetch the window', agents: s.again ? 'Write the changes' : `Set up ${list(S.a.agents.map((x) => AGENTS[x]))}`, start: s.again ? 'Start the window again' : 'Start the window', address: 'Get its private address' }
    const row = (j) => html`<li><div class="row"><i class="job ${j.is}"></i><span class="${j.is === 'todo' && 'todo'}"><b>${name[j.id]}</b>${j.id === 'fetch' && j.is === 'bad' ? small('Stopped while fetching its packages') : j.id === 'fetch' && j.is === 'now' ? html`${small(j.note ?? 'About 700 MB in all')}<div class="bar"><i></i></div>` : j.note && small(j.note)}</span></div></li>`
    const rows = html`<ul class="rows jobs">${jobs.map(row)}</ul>`
    if (trouble && at?.id === 'address' && !s.ended) {
      const page = signInLink(s.tailscale?.link), own = /\bbld'? (service|phone) /.test(trouble.command ?? '')
      return { id: 'serve', step: 8, c: 'blue', t: 'Tailscale asks once', h: 'Tailscale asks you once.', p: trouble.text, art: link(false), wait: 'Waiting for Tailscale',
        note: under('Stop here', 'finish'),
        work: (page || trouble.command) && steps(page ? ['Switch it on, on Tailscale’s own page.', 'Come back here.'] : own ? ['Press “Stop here”. Until then setup keeps other bld commands out.', html`Then run this in a new terminal.${cmd(trouble.command)}`] : [html`Run this in a second terminal.${cmd(trouble.command)}`, 'Come back here.']), main: page ? { label: 'Open that page', href: page } : null }
    }
    if (trouble) {
      const fetching = at?.id === 'fetch', early = jobs.every((j) => j.is === 'todo')
      return { id: 'trouble', step: 8, c: 'orange', t: fetching ? 'The download stopped' : 'Setup stopped', h: fetching ? 'The download stopped.' : 'Setup stopped.', p: early ? 'It had not begun yet.' : `What is here already is kept. ${s.ended ? 'Running setup again' : 'Trying again'} goes on from there.`,
        art: html`<div class="tower"><i class="face fell sleep"></i><i></i></div>`,
        work: html`${rows}<p class="text">${trouble.text}</p>${cmd(trouble.command)}
          ${trouble.lines.length > 0 && html`<details><summary>Show the last lines</summary><pre class="lines">${trouble.lines.join('\n')}</pre></details>`}
          ${!early && html`<p class="text">${s.ended ? '' : 'To stop here instead, close the terminal. '}<code>./bld undo</code> takes away what was written.</p>`}`,
        main: s.ended ? null : { label: 'Try again', act: 'retry' } }
    }
    const pair = s.screen === 'open'
    return { step: 8, c: 'pink', t: done ? 'Installed' : 'Installing', h: done ? 'bld is running.' : 'bld is moving in.', wait: 'Installing', status: done ? '' : at && name[at.id],
      p: done ? 'The window is up on this computer.' : s.again ? 'You may close this page: the terminal goes on.' : 'The first time takes some minutes. You may close this page: the terminal goes on.',
      art: html`<div class="tower">${jobs.map((j, i) => j.is === 'ok' ? html`<i class="face ${jobs[i + 1]?.is !== 'ok' && 'pop'}" style="order:${-i}"></i>` : html`<i class="dash" style="order:${-i}"></i>`)}</div>`,
      work: html`${rows}${s.mac && !s.again && html`<p class="text">macOS will say twice that “env” can run in the background. That is bld. Leave it on.</p>`}`,
      main: !done ? null : S.held ? { label: !pair ? 'Continue' : s.again && s.phone.needs_code ? `Pair ${s.phone.device}` : 'Set up your phone', act: 'on' } : { label: 'Finish', act: 'finish' } }
  },

  open() {
    const { device: name, ios, address, needs_code: code } = S.s.phone, picture = ios && address && qr(address)
    return { step: 9, c: 'yellow', t: 'Open it on your phone', h: ios ? `Now take ${name}.` : `Now go to ${name}.`, p: 'Tailscale must be on there.', art: link(true),
      work: html`<div class="beside"><div>${!address ? html`<p class="none">Its address is not there yet</p>` : picture || cmd(address)}
        ${steps(ios ? [picture ? 'Point the camera at the square. The page opens in Safari.' : 'Open this address in Safari.', html`Tap Share, then <b>Add to Home Screen</b>. Leave “Open as Web App” on.`, 'Open bld from its new icon.'] : ['Open this address in its browser.'], '')}
        <details><summary>It does not open?</summary><p>The first time can take a minute. Check that Tailscale is on, ${picture ? 'then open this address:' : 'then try again.'}</p>${picture && cmd(address)}</details></div>${phone('home')}</div>`,
      main: { label: code ? 'Get the code' : 'Continue', act: 'code' }, note: skip }
  },

  code() {
    const { code, device: name } = S.s.phone, over = code === 'over', shown = code === 'shown'
    return { step: 9, c: 'orange', t: 'The code', h: over ? 'That code is over.' : 'The code is in your terminal.', art: LOOK,
      p: over ? 'Each one works for five minutes.' : 'Your password first, then a code for the phone. This page never shows it.',
      work: html`<div class="beside"><div>${shown || over ? box(shown ? [`Type the code on ${name}.`, '', 'The code stands there.', '', 'It works once, for five minutes.'] : ['This code is over.']) : box([`Pairing ${name}.`, '', PROOF])}</div>${phone('pair')}</div>`,
      main: over ? { label: 'Get a new code', act: 'code' } : null, wait: shown ? 'Waiting for your phone' : 'Waiting for your terminal', act: under('Back', 'back'), note: skip }
  },

  allow: () => ({ step: 10, c: 'green', t: 'Let it answer', h: S.s.phone.needs_code ? 'Paired. May it answer Claude Code and local Codex permissions?' : 'May it answer Claude Code and local Codex permissions?', p: 'It can read already. Your yes in the terminal lets it answer for 30 days.', art: html`${face('wide')}<em class="ask up">?</em>${face('tall')}`,
    work: html`<div class="beside"><div>${box(['May your phone answer Claude Code and local Codex permission requests for 30 days?', '', 'Stop it any time with: bld answers off', '', 'Let it answer? (y/n)'])}</div>${phone('inbox')}</div>`, wait: 'Waiting for your terminal' }),

  question() {
    const { name, is, answer, open: command, say } = S.s.lane, off = is === 'off', asks = is === 'asks', done = is === 'answered', failed = is === 'failed', runs = !off && !asks && !done && !failed
    if (!has('claude')) return {
      step: 10, c: 'pink', t: 'Your first task', h: has('ultimate') ? 'Give your Pi Durable agent a task.' : has('codex') ? 'Give Codex a task.' : 'Give Gemini a task.', art: face(off ? 'sleep' : ''),
      work: failed ? html`<p>${name} did not start. Run <code>bld check</code> for help.</p>` : command && is !== 'starting'
        ? html`<p>Open ${name} in a terminal.</p>${cmd(command)}<p>Give it this task.</p>${cmd(say)}` : null,
      main: off ? { label: `Start ${name}`, act: 'start' } : is === 'starting' ? null : { label: 'Continue', act: 'skip' },
      wait: 'Starting the agent', note: off ? skip : ''
    }
    const said = off ? `${name} gets one small task: ask you something.` : asks ? 'Its question is on your phone.' : failed ? `${name} did not start.`
      : done ? `${answer ? `You said ${answer}. ` : ''}${name} goes on with it.` : say ? `${name} starts. Give it this sentence:` : `${name} starts.`
    return { step: 10, c: 'pink', t: 'Your first question', h: done ? 'That is all there is to it.' : 'Your first question.', p: done ? 'An agent asks, you tap, it goes on.' : 'One lane starts, asks, and waits for your tap.', art: html`${face(done ? 'pop' : '')}${asks && html`<em class="ask up">?</em>`}`,
      work: html`<div class="beside"><div><div class="lane"><b>${name}</b><span class="track ${runs && 'walk'}" style="--x:${asks ? 0.45 : done ? 1 : 0}">${face(off || failed ? 'sleep' : '')}</span><span class="st">${off ? 'not started' : asks ? 'asks you' : failed ? 'stopped' : 'working'}</span></div><p class="said">${said}</p>
        ${runs && cmd(say)}
        ${failed && command && html`<p class="text">Open it from a second terminal, there it says why:</p>${cmd(command)}`}
        ${(runs || asks) && command && html`<details><summary>Nothing on the phone?</summary><p>${has('claude') ? 'Claude Code may first ask in its terminal whether you trust the folder.' : 'Look into the lane.'} Open it from a second terminal:</p>${cmd(command)}</details>`}</div>${phone(asks || done ? is : 'inbox')}</div>`,
      main: off ? { label: `Start ${name}`, act: 'start' } : done || failed ? { label: 'Continue', act: 'skip' } : null, wait: asks ? 'Answer on the phone' : 'One moment', status: said, note: done || failed ? '' : skip }
  },

  // One computer after the other. The one whose turn it is has a line, or a code that is over.
  crew() {
    const all = S.s.crew ?? [], now = all.find((one) => one.line || one.is === 'over'), over = now?.is === 'over', trouble = over && S.s.error, wrong = trouble?.code === 'wrong_computer', came = all.filter((one) => one.is === 'in').map((one) => one.name)
    const me = S.s.computer, { name: lane, is } = S.s.lane, group = (n, here, row) => html`<section class="${here ? '' : 'pale'}"><h3>${n}</h3><p>${here && face(row ? '' : 'sleep', 'var(--green)')}<b>${here ? row || 'its lanes' : 'not here yet'}</b></p></section>`
    const picture = phone('', html`<div class="all"><div class="bartop">Agents</div><div class="in">${[group(me, true, is !== 'off' && lane), ...all.map((one) => group(one.name, one.is === 'in'))]}</div></div>`, S.a.devices.length ? undefined : 'What bld shows')
    return { step: 10, c: 'blue', id: over ? `${now.name} ${trouble?.code}` : now?.name, t: 'Your fleet', art: sea(came, !!now),
      h: now ? wrong ? 'Another computer answered.' : trouble ? html`No line for <span class="nw">${now.name}</span> yet.` : over ? 'That line is over.' : html`Bring <span class="nw">${now.name}</span> in.` : came.length === all.length ? 'All in one window.' : `${list(came)} ${came.length === 1 ? 'is' : 'are'} in.`,
      p: now ? wrong ? 'It did not know the code. Nothing was shared with it that counts.' : trouble ? 'Do what it says here, then get a new line.' : over ? `Each one works once, for an hour. Get a new one for ${now.name}.` : 'One line there, and its password. Then its lanes show up here.' : 'You see every lane from the same icon, and answer where you said yes.',
      work: html`<div class="beside"><div>${trouble && html`<p class="alert" role="alert">${trouble.text}</p>`}${now && !over && html`<p>In a terminal on <b>${now.name}</b>:</p>${cmd(now.line)}<p class="text fine">It works once, for an hour. A line you copied earlier no longer works.</p>
          <div class="there">${box([`It shows what ${me} may do there, and every file that changes.`, '', `Then it asks for the password of ${now.name}. bld never sees it.`, '', `May ${me} answer here, for 30 days? (y/n)`], '', `the terminal on ${now.name}`)}</div>
          <details><summary>Still waiting?</summary><p>If bld is there already, run only the last part in its folder.</p><p>Press “Later” to go on without it. When setup is done, run this here. It says what is wrong and gives a new line:</p>${cmd(`bld computers add ${now.name}`)}<p class="fine">${SSH}</p></details>`}
        <details><summary>What if one does not answer?</summary><p>Its lanes stay in the list, marked as last seen. The others go on.</p></details></div>${picture}</div>`,
      main: !now ? { label: 'Continue', act: 'skip' } : over ? { label: 'Get a new line', act: 'line', v: now.name } : null, wait: now && `Waiting for ${now.name}`, note: now && under('Later', 'skip'), told: !!trouble }
  },

  done() {
    const left = S.s.left, { start, check, undo } = S.s.commands, part = (text, command) => command && html`<li>${text}${cmd(command)}</li>`
    return { step: 10, c: 'green', t: 'Done', h: 'bld is ready.', p: left ? `${COUNT[left.length] ?? 'Some things are'} left for you. The rest is for tomorrow.` : 'The rest is for tomorrow.', art: crowd(S.a.projects.map((p) => project(p).name)),
      work: html`<div class="todo">${left?.length > 0 && html`<h2>After Finish, in a new terminal</h2><ul>${left.map((l) => html`<li>${l.text}${cmd(l.command)}</li>`)}</ul>`}
        <h2>From tomorrow, in a new terminal</h2><ul>${part('Start a lane. After a restart, start each one again.', start)}${part('Something is off? This looks at every part and names what helps.', check)}${part('Take bld away and put your files back.', undo)}</ul></div>`,
      main: left ? { label: 'Finish', act: 'finish' } : null, wait: 'Looking at every part' }
  },

  over() {
    const kept = S.s.again && S.s.plan?.same && !S.s.missing.length, early = S.s.jobs.some((j) => j.id === 'address' && j.is === 'now')
    return { step: 10, c: 'lilac', t: 'Finished', h: kept ? 'Nothing was changed.' : 'You can close this page.', p: html`This address has ended. To change an answer, run <code>bld setup</code> again.`, art: BOSS,
      work: html`<div class="mid">${box(kept ? ['Everything is already as you want it.', 'Nothing was changed.'] : early ? ['bld runs, but no private address leads to it yet.', 'See what helps with: bld check'] : ['Setup is done.', 'Look again any time with: bld check'])}</div>` }
  },

  again: () => ({ step: 7, c: 'green', t: 'Setup again', h: S.s.unread && !S.a.devices.length ? 'Choose your devices again.' : S.s.missing.length ? 'Something is still missing.' : !there('codex') ? 'Check your agents.' : 'All as you left it.', p: !there('codex') ? noCodex : S.s.unread && !S.a.devices.length ? 'The rest is as you left it.' : S.s.missing.length ? 'Your answers are kept.' : 'Change what you like.', art: crowd(S.a.projects.map((p) => project(p).name)),
    work: html`${S.s.missing.length > 0 && html`<div class="todo"><ul>${S.s.missing.map((l) => html`<li>${l.text}</li>`)}</ul></div>`}${rowsOf(answers(S.a))}`, main: S.s.plan?.same ? { label: S.s.missing.length ? 'Go on' : 'Keep everything', act: 'keep' } : { label: 'See what changes', act: 'plan' } }),
}
function folder() {
  const { path, short, inside } = S.dir, parts = short.split('/'), home = parts.length < 2, up = (i) => path.split('/').slice(0, path.split('/').length - parts.length + i + 1).join('/')
  return { id: 'folder', step: 2, c: 'green', t: 'Another folder', h: 'Choose another folder.', p: 'Open the one your project is in.', art: crowd(home ? [] : [base(path)]),
    work: html`<nav class="crumbs" aria-label="Where you are">${parts.map((p, i) => i === parts.length - 1 ? html`<b>${i ? p : 'Home'}</b>` : html`<button type="button" data-do="folder" data-v="${up(i)}" data-k="c-${i}">${i ? p : 'Home'}</button><span>/</span>`)}</nav>
      ${inside.length ? html`<ul class="rows">${inside.map((d) => html`<li><button type="button" class="row pickone go" data-do="folder" data-v="${d.path}" data-k="d-${d.path}"><b>${d.name}</b></button></li>`)}</ul>` : html`<p class="text">No folders in here.</p>`}`,
    main: { label: home ? 'Add this folder' : `Add ${base(path)}`, act: 'add', off: home }, note: home ? 'Open a folder first' : '', act: under('Back', 'leave') }
}
// Without a state: setup has ended, or this page is no longer the one that counts. Only words of the page itself.
const stopped = () => ({ step: 0, c: 'yellow', t: 'The page has ended', art: html`${face('wide')}<em class="ask up">?</em>`,
  h: S.end === 'closed' ? 'Closed halfway?' : 'Setup has ended in the terminal.',
  p: S.end === 'closed' ? 'Your answers are kept as long as the terminal is open. This page is no longer the one it uses.' : 'Is it still open? Press Enter there.',
  work: html`<div class="mid">${box(['Page closed? Press Enter, and it opens again where you were.'])}</div>` })
function view() {
  const s = S.s, key = !s ? S.end : s.ended && !s.trouble ? s.screen === 'over' ? 'over' : 'gone' : S.held ? 'install' : s.screen
  const v = SCREENS[key]?.() ?? stopped()
  return { ...v, id: `${key}/${v.id ?? ''}` }
}

// Drawing: only what changed, with the keyboard where it was
function paint(el, made) {
  const { text } = made instanceof Markup ? made : html`${made}`
  if (el.drawn === text) return
  const k = el.contains(document.activeElement) && document.activeElement.dataset.k, at = k && document.activeElement.selectionStart
  const opened = [...el.querySelectorAll('details')].map((d) => d.open)
  el.innerHTML = el.drawn = text
  el.querySelectorAll('details').forEach((d, i) => { d.open = !!opened[i] })
  if (!k) return
  const f = $(`[data-k="${CSS.escape(k)}"]`, el)
  f?.focus({ preventScroll: true })
  if (['search', 'text'].includes(f?.type)) f.setSelectionRange(at, at)
}
let shown = null
function draw() {
  if (!S.s && !S.end) return
  const v = view(), entering = v.id !== shown, work = $('.work'), way = $('.way'), parts = [$('.say'), $('.art'), work], m = S.stuck ? { label: 'Try again', act: 'unstick' } : !S.slow && v.main
  shown = v.id
  document.title = `${v.t} - bld setup`
  document.documentElement.style.setProperty('--flood', `var(--${v.c})`)
  if (entering) for (const el of parts) { el.drawn = null; el.replaceChildren(); el.classList.remove('enter'); void el.offsetWidth; el.classList.add('enter') }
  paint(parts[0], html`<h1 tabindex="-1">${v.h}</h1><p>${v.p}</p>`)
  paint(parts[1], v.art); paint(work, v.work)
  if (way.dataset.at !== String(v.step)) { way.dataset.at = v.step; way.style.setProperty('--at', v.step / 10); way.classList.remove('hop'); void way.offsetWidth; way.classList.add('hop') }
  way.setAttribute('aria-label', `Step ${v.step} of 10`); way.hidden = !v.step
  const wait = S.stuck ? '' : S.slow ? 'One moment' : (!m || m.href && S.opened) && v.wait
  paint($('.foot'), html`${v.back ? under('Back', 'go', v.back) : v.act}${v.note && html`<span class="note ${v.note instanceof Markup ? '' : 'hint'}">${v.note}</span>`}
    ${wait && html`<span class="wait"><span class="dots" aria-hidden="true"><i></i><i></i><i></i></span>${wait}</span>`}
    ${m && (m.href ? html`<a class="pill ${S.opened && 'less'}" href="${m.href}" target="_blank" rel="noopener noreferrer" data-k="main">${S.opened ? 'Open it again' : m.label}</a>` : html`<button type="button" class="pill" data-k="main" data-do="${m.act}" data-v="${m.v}" ${m.off && html`disabled`}>${m.label}</button>`)}`)
  $('.foot').classList.toggle('bare', !$('.foot').childElementCount)
  paint($('.right>.alert'), S.stuck && 'Setup has not answered this click for ten seconds. Your terminal may say why. Or try again.' || S.said || !v.told && S.s?.error?.text || v.alert || S.s?.telemetryNote)
  paint($('.status'), v.status || wait)
  if (!entering) return
  work.scrollTop = 0; scrollTo(0, 0)
  $('h1').focus({ preventScroll: true })
}

// What a click does. Most of it is a proposal to setup.
const DO = {
  go: (to) => send('answer', { answers: given(), screen: to }),
  done: () => S.ret === 'changes' ? DO.plan() : DO.go(S.ret),
  plan: () => send('plan', { answers: given() }),
  unstick: () => S.stuck?.(),
  make: () => send('make', { plan: S.s.plan.id }),
  look: () => send('look'), signin: () => send('signin'), back: () => send('back'), retry: () => send('retry'), code: () => send('code'),
  start: () => send('start_lane'), line: (computer) => send('line', { computer }), skip: () => send('skip'), keep: () => send('keep'), finish: () => send('finish'),
  async edit(to) { const from = S.s.screen; await DO.go(to); if (S.s?.screen === to) { S.ret = from; draw() } },
  on() { S.held = false; draw() },
  all() { S.all = true; draw() },
  files() { S.files = !S.files; draw(); if (S.files) $('.files h2').scrollIntoView({ block: 'nearest' }) },
  leave() { S.dir = null; draw() },
  add() {
    const { path, short } = S.dir
    S.names[path] = { path, short, name: base(path) }
    S.listed.add(path)
    if (!S.a.projects.includes(path)) S.a.projects.push(path)
    Object.assign(S, { dir: null, find: '', saw: base(path) })
    draw()
  },
  async folder(path) {
    const got = await send('folders', { path })
    if (!got) return
    S.dir = got; draw()
    $('h1').focus({ preventScroll: true }); $('.work').scrollTop = 0
  },
  async copy(text, button) {
    try { await navigator.clipboard.writeText(text) } catch {
      const t = Object.assign(document.createElement('textarea'), { value: text, className: 'sr' })
      document.body.append(t); t.select(); document.execCommand('copy'); t.remove(); button.focus()
    }
    button.textContent = 'Copied'
    setTimeout(() => { button.textContent = 'Copy' }, 1600)
  },
}
document.addEventListener('click', (e) => {
  const b = e.target.closest('[data-do]')
  if (b && !b.disabled) DO[b.dataset.do](b.dataset.v, b)
  if (e.target.closest('a.pill')) { S.opened = true; draw() }
})
document.addEventListener('change', (e) => {
  const key = e.target.dataset.tick, v = e.target.value, on = e.target.checked
  if (!key) return
  if (key === 'flag') S.a[v] = on
  else if (key === 'fleet') {  // A computer of the fleet runs agents, so it cannot open bld.
    const order = (S.s.computers ?? []).map((c) => c.id)
    S.a.fleet = S.a.fleet.filter((one) => one.id !== v)
    if (on) S.a.fleet.push({ id: v, ssh: S.s.computers.find((c) => c.id === v)?.name ?? v })
    S.a.fleet.sort((x, y) => order.indexOf(x.id) - order.indexOf(y.id))
    S.a.devices = S.a.devices.filter((id) => !mate(id))
  }
  else S.a[key] = on ? [...S.a[key], v] : S.a[key].filter((x) => x !== v)
  if (key === 'agents') S.a.agents.sort()
  if (key === 'projects' && on) S.listed.add(v)
  S.saw = !on ? '' : key === 'projects' ? project(v).name : key === 'fleet' ? mate(v).ssh : v
  S.said = ''
  draw()
})
document.addEventListener('input', (e) => {
  const { find, ssh } = e.target.dataset, { value } = e.target
  if (find !== undefined) S.find = value
  else if (ssh !== undefined) { mate(ssh).ssh = value; S.said = '' }
  else return
  draw()
})
addEventListener('hashchange', () => { if (location.hash.length > 1) location.reload() })
enter()

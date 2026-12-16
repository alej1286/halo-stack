local PlainTextView = require("plain_text_view.min")
local XpCoin = {}
local RISE_SEC = 0.7
local HOLD_SEC = 1.0
local SHIMMER_SEC = 0.12
local GLYPHS = {
['+'] = { '.....', '..#..', '..#..', '#####', '..#..', '..#..', '.....' },
['X'] = { '#...#', '#...#', '.#.#.', '..#..', '.#.#.', '#...#', '#...#' },
['P'] = { '####.', '#...#', '#...#', '####.', '#....', '#....', '#....' },
[' '] = { '.....', '.....', '.....', '.....', '.....', '.....', '.....' },
['0'] = { '.###.', '#...#', '#..##', '#.#.#', '##..#', '#...#', '.###.' },
['1'] = { '..#..', '.##..', '..#..', '..#..', '..#..', '..#..', '.###.' },
['2'] = { '.###.', '#...#', '....#', '...#.', '..#..', '.#...', '#####' },
['3'] = { '####.', '....#', '....#', '.###.', '....#', '....#', '####.' },
['4'] = { '...#.', '..##.', '.#.#.', '#..#.', '#####', '...#.', '...#.' },
['5'] = { '#####', '#....', '####.', '....#', '....#', '#...#', '.###.' },
['6'] = { '.###.', '#....', '#....', '####.', '#...#', '#...#', '.###.' },
['7'] = { '#####', '....#', '...#.', '..#..', '.#...', '.#...', '.#...' },
['8'] = { '.###.', '#...#', '#...#', '.###.', '#...#', '#...#', '.###.' },
['9'] = { '.###.', '#...#', '#...#', '.####', '....#', '....#', '.###.' },
}
local GLYPH_COLS = 5
local GLYPH_ROWS = 7
local MAX_BLOCK_W = 132 -- widest word that stays inside the battery ring
local Y_TO_CENTER = 128
local COLORS = { 0xF0C800, 0xF08C00, 0xDC1E1E, 0x3CC81E, 0x00B4DC, 0xB4DC00 }
local SPARKLE = { 0xFFFFFF, 0xFFD93D }
local GLYPH_W = 16
local GLYPH_H = 16
local MAX_CHARS = 7
local GOLD = 0xFFD93D
local OUTLINE = 0x333333
local anim = nil
local function text_len(s)
local n = 0
for _ in string.gmatch(s, '[%z\1-\127\194-\244][\128-\191]*') do
n = n + 1
end
return n
end
local function all_glyphs(s)
for i = 1, #s do
if GLYPHS[string.sub(s, i, i)] == nil then
return false
end
end
return true
end
local function big_layout(n)
for _, scale in ipairs({ 6, 4 }) do
local gap = scale
local w = n * GLYPH_COLS * scale + (n - 1) * gap
if w <= MAX_BLOCK_W then
return scale, gap, w, GLYPH_ROWS * scale
end
end
return nil
end
local function erase(x, y, w, h)
frame.display.rect(x, y, w, h, 0x000000, true)
end
local RING_INNER_R = 110
local RING_GAP = 2
local function lowest_y_inside_ring(hw, bh)
local dy = math.floor(math.sqrt(RING_INNER_R * RING_INNER_R - hw * hw))
return Y_TO_CENTER + dy - RING_GAP - bh
end
function XpCoin.start(text)
if frame.HARDWARE_VERSION == 'Frame' then
return false
end
local t = string.gsub(text or '', '\n', ' ')
if t == '' then
return false
end
local a = { text = t, t0 = frame.time.utc(), last_y = nil, last_step = -1 }
local scale, gap, w, h = nil, nil, nil, nil
if all_glyphs(t) then
scale, gap, w, h = big_layout(#t)
end
if scale ~= nil then
a.big = true
a.scale, a.gap, a.w, a.h = scale, gap, w, h
local p = 10
a.y_from = math.min(200, lowest_y_inside_ring(w // 2 + p, h + 2 * p) + p)
a.y_to = Y_TO_CENTER - h // 2
else
local cols = text_len(t)
if cols > MAX_CHARS then
return false
end
a.big = false
a.w = cols * GLYPH_W
a.h = GLYPH_H
a.y_from = 196
a.y_to = 132
end
a.x = 128 - a.w // 2
anim = a
return true
end
function XpCoin.active()
return anim ~= nil
end
local function pad(a)
return a.big and 10 or 2
end
local function draw_big(a, y, step)
local s = a.scale
local x0 = a.x
for i = 1, #a.text do
local rows = GLYPHS[string.sub(a.text, i, i)]
local color = COLORS[((i - 1 + step) % #COLORS) + 1]
for r = 1, GLYPH_ROWS do
local row = rows[r]
local c = 1
while c <= GLYPH_COLS do
if string.sub(row, c, c) == '#' then
local run = c
while run < GLYPH_COLS and string.sub(row, run + 1, run + 1) == '#' do
run = run + 1
end
frame.display.rect(x0 + (c - 1) * s, y + (r - 1) * s,
(run - c + 1) * s, s, color, true)
c = run + 1
else
c = c + 1
end
end
end
x0 = x0 + GLYPH_COLS * s + a.gap
end
local sp = SPARKLE[(step % #SPARKLE) + 1]
local p = pad(a)
if step % 2 == 0 then
frame.display.rect(a.x - p, y - p, 4, 4, sp, true)
frame.display.rect(a.x + a.w + p - 4, y + a.h + p - 4, 4, 4, sp, true)
else
frame.display.rect(a.x + a.w + p - 4, y - p, 4, 4, sp, true)
frame.display.rect(a.x - p, y + a.h + p - 4, 4, 4, sp, true)
end
end
local function draw_small(a, y)
local x = a.x
pcall(frame.display.set_font, 0, GLYPH_W, 1)
frame.display.text(a.text, x + 2, y, OUTLINE)
frame.display.text(a.text, x - 2, y, OUTLINE)
frame.display.text(a.text, x, y + 2, OUTLINE)
frame.display.text(a.text, x, y - 2, OUTLINE)
frame.display.text(a.text, x, y, GOLD)
PlainTextView.set_hud_font_size(PlainTextView.get_hud_font_size())
end
function XpCoin.tick(ui, in_power_save)
local a = anim
if a == nil then
return
end
if in_power_save then
anim = nil
return
end
local p = pad(a)
local elapsed = frame.time.utc() - a.t0
if elapsed >= RISE_SEC + HOLD_SEC then
if a.last_y ~= nil then
erase(a.x - p, a.last_y - p, a.w + 2 * p, a.h + 2 * p)
end
anim = nil
if ui.bg and ui.bg.invalidate then
ui.bg:invalidate()
end
ui:invalidate()
return
end
local t = elapsed / RISE_SEC
if t > 1.0 then
t = 1.0
end
local ease = 1.0 - (1.0 - t) * (1.0 - t)
local y = math.floor(a.y_from + (a.y_to - a.y_from) * ease + 0.5)
local step = math.floor(elapsed / SHIMMER_SEC)
if y == a.last_y and (not a.big or step == a.last_step) then
return
end
if a.last_y ~= nil then
erase(a.x - p, a.last_y - p, a.w + 2 * p, a.h + 2 * p)
end
if a.big then
draw_big(a, y, step)
else
draw_small(a, y)
end
a.last_y = y
a.last_step = step
end
return XpCoin

local View = require("view.min")
local HUD_FONT_MIN = 8
local HUD_FONT_MAX = 16
local HUD_FONT_DEFAULT = 8
local hud_font_size = HUD_FONT_DEFAULT
local function clamp_hud_font(n)
if type(n) ~= 'number' then
return HUD_FONT_DEFAULT
end
n = math.floor(n)
if n < HUD_FONT_MIN then
return HUD_FONT_MIN
end
if n > HUD_FONT_MAX then
return HUD_FONT_MAX
end
return n
end
local function apply_hud_font()
if frame.HARDWARE_VERSION == 'Frame' then
return
end
local fw = 8
if hud_font_size >= HUD_FONT_MAX then
fw = 16
end
pcall(frame.display.set_font, 0, fw, 1)
end
local function char_wh()
if frame.HARDWARE_VERSION == 'Frame' then
return 10, 16
end
return hud_font_size, hud_font_size
end
local function glyph_w()
if frame.HARDWARE_VERSION == 'Frame' then
return 10
end
if hud_font_size >= HUD_FONT_MAX then
return 16
end
return 8
end
local function utf8_len(s)
local n = 0
local i = 1
local len = #s
while i <= len do
local c = string.byte(s, i)
if c < 128 then
i = i + 1
elseif c < 224 then
i = i + 2
elseif c < 240 then
i = i + 3
else
i = i + 4
end
n = n + 1
end
return n
end
apply_hud_font()
local MAX_LINES_CAP = 8
local function wrap_lines(text, max_cols, max_lines)
local lines = {}
if text == nil or text == '' or max_cols < 1 or max_lines < 1 then
return lines
end
text = string.gsub(text, '\n', ' ')
text = string.gsub(text, '^%s+', '')
text = string.gsub(text, '%s+$', '')
if text == '' then
return lines
end
local overflow = false
local current = ''
local function push(line)
if #lines >= max_lines then
overflow = true
return
end
table.insert(lines, line)
end
local function flush_hard(token)
local i = 1
while i <= #token do
if #lines >= max_lines then
overflow = true
return
end
local last = i + max_cols - 1
if last >= #token then
push(string.sub(token, i))
return
end
push(string.sub(token, i, last))
i = last + 1
end
end
for token in string.gmatch(text, '%S+') do
if #lines >= max_lines then
overflow = true
break
end
if #token > max_cols then
if current ~= '' then
push(current)
current = ''
end
flush_hard(token)
elseif current == '' then
current = token
elseif #current + 1 + #token <= max_cols then
current = current .. ' ' .. token
else
push(current)
current = token
end
end
if current ~= '' then
if #lines < max_lines then
table.insert(lines, current)
else
overflow = true
end
end
if overflow and #lines > 0 then
local last = lines[#lines]
if string.sub(last, -3) ~= '…' then
if #last >= max_cols then
lines[#lines] = string.sub(last, 1, max_cols - 1) .. '…'
else
lines[#lines] = last .. '…'
end
end
end
return lines
end
local PlainTextView = setmetatable({}, {__index = View})
PlainTextView.__index = PlainTextView
local breathing_cycle_count = 0
local breathing_power_is_off = false
local breathing_last_elapsed = -1
function PlainTextView.set_hud_font_size(n)
hud_font_size = clamp_hud_font(n)
apply_hud_font()
end
function PlainTextView.get_hud_font_size()
return hud_font_size
end
function PlainTextView:update(dt)
if self.breathing then
local now = frame.time.utc()
local cycle_off_duration = math.min(1.0 + breathing_cycle_count, 12.0)
local cycle_total = 3.0 + cycle_off_duration
local elapsed = (now - (self.breathing_t0 or now)) % cycle_total
local intensity
if elapsed < 1.0 then
intensity = elapsed / 1.0
if breathing_power_is_off then
pcall(frame.display.power_save, false)
breathing_power_is_off = false
end
elseif elapsed < 2.0 then
intensity = 1.0
elseif elapsed < 3.0 then
intensity = 1.0 - (elapsed - 2.0) / 1.0
else
intensity = 0.0
if not breathing_power_is_off then
pcall(frame.display.power_save, true)
breathing_power_is_off = true
end
if breathing_last_elapsed >= 0 and breathing_last_elapsed > elapsed then
breathing_cycle_count = breathing_cycle_count + 1
end
end
breathing_last_elapsed = elapsed
local step = math.floor(intensity * 18)
local gray = step * 12
local col = gray * 65536 + gray * 256 + gray
if col ~= self.color then
self.color = col
self:invalidate()
end
end
end
local ICONS = {
heart = {
color = 0xE0245E,
rows = { '.##.##.', '#######', '#######', '.#####.', '..###..', '...#...' },
},
wave = {
color = 0xFFC83D,
rows = {
'.#.#.#..', '.#.#.#.#', '.#.#.#.#', '.#######',
'########', '.#######', '..#####.', '...###..',
},
},
swords = {
color = 0xD8D8D8,
rows = {
'#.......#', '.#.....#.', '..#...#..', '...#.#...', '....#....',
'...#.#...', '.##...##.', '.##...##.', '#.......#',
},
},
}
local ICON_SUFFIXES = {
{ '\226\157\164\239\184\143', 'heart' },
{ '\226\157\164', 'heart' },
{ '\226\154\148\239\184\143', 'swords' },
{ '\226\154\148', 'swords' },
{ '\240\159\145\139', 'wave' },
}
local function split_icon(text)
for _, entry in ipairs(ICON_SUFFIXES) do
local suffix = entry[1]
if #text >= #suffix and string.sub(text, -#suffix) == suffix then
local before = string.sub(text, 1, #text - #suffix)
before = string.gsub(before, '%s+$', '')
return before, ICONS[entry[2]]
end
end
return nil
end
local function draw_icon(icon, x0, y0, s)
local rows = icon.rows
local cols = #rows[1]
for r, row in ipairs(rows) do
local c = 1
while c <= cols do
if string.sub(row, c, c) == '#' then
local run = c
while run < cols and string.sub(row, run + 1, run + 1) == '#' do
run = run + 1
end
frame.display.rect(x0 + (c - 1) * s, y0 + (r - 1) * s, (run - c + 1) * s, s, icon.color, true)
c = run + 1
else
c = c + 1
end
end
end
end
local function draw_icon_alone(self, icon)
local cols, nrows = #icon.rows[1], #icon.rows
local s = math.max(1, math.min(6, math.floor(self.w / cols), math.floor(self.h / nrows)))
draw_icon(icon,
self.x + math.floor((self.w - cols * s) / 2),
self.y + math.floor((self.h - nrows * s) / 2), s)
end
function PlainTextView:render()
self:clear()
local body = self.text
local icon = nil
if frame.HARDWARE_VERSION ~= 'Frame' and body then
local before, found = split_icon(body)
if found then
if before == '' then
draw_icon_alone(self, found)
self.is_dirty = false
return
end
body, icon = before, found
end
end
apply_hud_font()
if body and (self.color == nil or self.color > 0) then
local col = self.color or 0xFFFFFF
local CHAR_W, CHAR_H = char_wh()
local DRAW_W = glyph_w()
local icon_s, icon_h = 2, 0
if icon then
icon_h = #icon.rows * icon_s + 4
end
local text_h = math.max(CHAR_H, self.h - icon_h)
local max_cols = math.max(1, math.floor(self.w / CHAR_W))
local max_lines = math.max(1, math.min(MAX_LINES_CAP, math.floor(text_h / CHAR_H)))
local lines = wrap_lines(body, max_cols, max_lines)
local block_h = #lines * CHAR_H
local y0 = self.y + math.floor((self.h - block_h - icon_h) / 2)
if icon then
local cols = #icon.rows[1]
draw_icon(icon,
self.x + math.floor((self.w - cols * icon_s) / 2),
y0 + block_h + 4, icon_s)
end
for i, line in ipairs(lines) do
local cols = utf8_len(line)
local x = self.x + math.floor((self.w - (cols * DRAW_W)) / 2)
if x < self.x then
x = self.x
end
local y = y0 + (i - 1) * CHAR_H
if frame.HARDWARE_VERSION ~= 'Frame' then
frame.display.text(line, x, y, col)
else
frame.display.text(line, x, y)
end
end
end
self.is_dirty = false
end
function PlainTextView:set_text(text, breathing)
self.text = text
if breathing or (text and string.sub(text, 1, 20) == "Capturing for memory") then
self.breathing = true
self.breathing_t0 = frame.time.utc()
breathing_cycle_count = 0
breathing_power_is_off = false
breathing_last_elapsed = -1
self.color = 0xFFFFFF
else
self.breathing = false
breathing_cycle_count = 0
breathing_power_is_off = false
breathing_last_elapsed = -1
self.color = 0xFFFFFF
pcall(frame.display.power_save, false)
end
self:invalidate()
end
function PlainTextView:clear_text()
self.text = nil
self.breathing = false
self.color = 0xFFFFFF
self:invalidate()
end
return PlainTextView

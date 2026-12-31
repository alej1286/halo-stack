local View = require("view.min")
local PlainTextView = require("plain_text_view.min")
local TeleprompterView = setmetatable({}, {__index = View})
TeleprompterView.__index = TeleprompterView
TeleprompterView.type = "TeleprompterView"
local READ = 0x5A5A5A
local CURRENT = 0x3C8CFF
local AHEAD = 0xFFFFFF
local CENTER = 128
local INNER_RADIUS = 108
local MAX_BLOCK_W = 192
local MAX_ROWS = { [8] = 8, [16] = 5, [24] = 4, [32] = 3 }
function TeleprompterView:new(x, y, w, h)
local obj = View.new(self, x, y, w, h)
obj.words = {}
obj.word_line = {}
obj.word_col = {}
obj.split = {}
obj.line_count = 0
obj.cursor = 0
obj.top = 1
obj.font = 16
obj.rows = 4
obj.cols = 12
obj.line_h = 20
obj.full = true
obj.from = nil
obj.to = nil
return obj
end
local function normalize_font(font)
if MAX_ROWS[font] == nil then
return 16
end
return font
end
function TeleprompterView:set_script(text, font, rows)
self.prev = { self.x, self.y, self.w, self.h }
font = normalize_font(font)
rows = rows or 4
if rows < 2 then
rows = 2
end
if rows > MAX_ROWS[font] then
rows = MAX_ROWS[font]
end
local gap = math.max(4, font // 4)
local line_h = font + gap
local h = rows * line_h
local half = h / 2
local half_w = math.floor(math.sqrt(INNER_RADIUS * INNER_RADIUS - half * half))
local cols = math.min(MAX_BLOCK_W // font, (2 * half_w) // font)
if cols < 1 then
cols = 1
end
self.font = font
self.rows = rows
self.cols = cols
self.line_h = line_h
self.w = cols * font
self.h = h
self.x = CENTER - self.w // 2
self.y = CENTER - h // 2
local words, word_line, word_col, split = {}, {}, {}, {}
local line, col = 1, 0
for w in string.gmatch(text or '', '%S+') do
local i = #words + 1
words[i] = w
if #w > cols then
if col > 0 then
line = line + 1
col = 0
end
local pieces = {}
local start = 1
while start <= #w do
if start > 1 then
line = line + 1
end
local piece = string.sub(w, start, start + cols - 1)
pieces[#pieces + 1] = { line, 0, piece }
col = #piece
start = start + cols
end
split[i] = pieces
word_line[i] = pieces[1][1]
word_col[i] = 0
else
local need = #w
if col > 0 then
need = need + 1
end
if col > 0 and col + need > cols then
line = line + 1
col = 0
end
if col > 0 then
col = col + 1
end
word_line[i] = line
word_col[i] = col
col = col + #w
end
end
self.words = words
self.word_line = word_line
self.word_col = word_col
self.split = split
self.line_count = (#words > 0) and line or 0
self.cursor = 0
self.top = 1
self.full = true
self.from = nil
self.to = nil
self.is_dirty = true
return #words
end
function TeleprompterView:top_for(cursor)
local line = 1
if cursor > 0 and self.word_line[cursor] then
line = self.word_line[cursor]
end
local top = line - 1
local last_top = self.line_count - self.rows + 1
if top > last_top then
top = last_top
end
if top < 1 then
top = 1
end
return top
end
function TeleprompterView:set_cursor(index)
local n = #self.words
if index < 0 then
index = 0
end
if index > n + 1 then
index = n + 1
end
if index == self.cursor then
return
end
local old = self.cursor
self.cursor = index
local top = self:top_for(math.min(index, n))
if top ~= self.top then
self.top = top
self.full = true
elseif not self.full then
local a, b = old, index
if a > b then
a, b = b, a
end
if self.from == nil or a < self.from then
self.from = a
end
if self.to == nil or b > self.to then
self.to = b
end
end
self.is_dirty = true
end
function TeleprompterView:color_of(i)
if i < self.cursor then
return READ
end
if i == self.cursor then
return CURRENT
end
return AHEAD
end
function TeleprompterView:draw_piece(line, col, text, color)
if line < self.top or line >= self.top + self.rows then
return
end
local x = self.x + col * self.font
local y = self.y + (line - self.top) * self.line_h
frame.display.text(text, x, y, color)
end
function TeleprompterView:draw_word(i)
local color = self:color_of(i)
local pieces = self.split[i]
if pieces ~= nil then
for _, p in ipairs(pieces) do
self:draw_piece(p[1], p[2], p[3], color)
end
return
end
self:draw_piece(self.word_line[i], self.word_col[i], self.words[i], color)
end
function TeleprompterView:render()
if frame.HARDWARE_VERSION == 'Frame' then
return
end
pcall(frame.display.set_font, 0, self.font, 1)
if self.full then
local p = self.prev
if p ~= nil then
frame.display.rect(p[1], p[2], p[3], p[4], 0x000000, true)
self.prev = nil
end
self:clear()
local last_line = self.top + self.rows
for i = 1, #self.words do
if self.word_line[i] >= last_line then
break
end
self:draw_word(i)
end
elseif self.from ~= nil then
local first = math.max(1, self.from)
local last = math.min(#self.words, self.to)
for i = first, last do
self:draw_word(i)
end
end
self.full = false
self.from = nil
self.to = nil
PlainTextView.set_hud_font_size(PlainTextView.get_hud_font_size())
end
function TeleprompterView:invalidate()
self.full = true
self.is_dirty = true
end
function TeleprompterView:clear_text()
self.words = {}
self.word_line = {}
self.word_col = {}
self.split = {}
self.line_count = 0
self.cursor = 0
end
return TeleprompterView

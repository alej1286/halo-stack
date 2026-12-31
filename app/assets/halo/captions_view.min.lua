local View = require("view.min")
local PlainTextView = require("plain_text_view.min")
local CaptionsView = setmetatable({}, {__index = View})
CaptionsView.__index = CaptionsView
CaptionsView.type = "CaptionsView"
local COLORS = { [0] = 0xFFFFFF, [1] = 0x9A9A9A, [2] = 0x5A5A5A }
local MARK = 0x3C8CFF
local MARK_GAP = 14
local MARK_X = 120
local MARK_W = 16
function CaptionsView:new(x, y, w, h)
local obj = View.new(self, x, y, w, h)
obj.lines = {}
obj.font = 16
obj.lh = 20
obj.prev = nil
return obj
end
function CaptionsView:set_screen(s)
self.prev = { self.x, self.y, self.w, self.h }
self.font = s.font
self.x = s.x
self.y = s.y
self.w = s.w
self.h = s.h
self.lh = s.lh
self.lines = s.lines
self.is_dirty = true
end
function CaptionsView:render()
if frame.HARDWARE_VERSION == 'Frame' then
return
end
local p = self.prev
if p ~= nil then
frame.display.rect(p[1], p[2], p[3], p[4], 0x000000, true)
frame.display.rect(MARK_X, math.max(0, p[2] - MARK_GAP), MARK_W, MARK_GAP, 0x000000, true)
self.prev = nil
end
frame.display.rect(self.x, self.y, self.w, self.h, 0x000000, true)
frame.display.rect(MARK_X, self.y - MARK_GAP, MARK_W, MARK_GAP, 0x000000, true)
pcall(frame.display.set_font, 0, 8, 1)
frame.display.text('CC', 120, self.y - MARK_GAP, MARK)
pcall(frame.display.set_font, 0, self.font, 1)
for i, line in ipairs(self.lines) do
frame.display.text(line[2], self.x, self.y + (i - 1) * self.lh, COLORS[line[1]] or 0xFFFFFF)
end
PlainTextView.set_hud_font_size(PlainTextView.get_hud_font_size())
end
function CaptionsView:invalidate()
self.is_dirty = true
end
function CaptionsView:clear_text()
self.lines = {}
end
return CaptionsView

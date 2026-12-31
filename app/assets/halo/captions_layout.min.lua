local BaseLayout = require("base_layout.min")
local CaptionsView = require("captions_view.min")
local CaptionsLayout = setmetatable({}, {__index = BaseLayout})
CaptionsLayout.__index = CaptionsLayout
function CaptionsLayout:new()
local obj = BaseLayout:new(0, 0, 256, 256)
obj.type = "CaptionsLayout"
obj:add_child("body", CaptionsView:new(32, 88, 192, 60))
return obj
end
return CaptionsLayout

local BaseLayout = require("base_layout.min")
local TeleprompterView = require("teleprompter_view.min")
local TeleprompterLayout = setmetatable({}, {__index = BaseLayout})
TeleprompterLayout.__index = TeleprompterLayout
function TeleprompterLayout:new()
local obj = BaseLayout:new(0, 0, 256, 256)
obj.type = "TeleprompterLayout"
obj:add_child("body", TeleprompterView:new(32, 88, 192, 80))
return obj
end
return TeleprompterLayout

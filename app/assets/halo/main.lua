local app_version = require('app_version.min')
local data = require('data.min')
local camera = require('camera.min')
local code = require('code.min')
local battery = require('battery.min')
local text_sprite_block = require('text_sprite_block.min')
local image_sprite_block = require('image_sprite_block.min')
local TextLayout = require("text_layout.min")
local PlainTextView = require("plain_text_view.min")
local XpCoin = require("xp_coin.min")
local PlainTextLayout = require("plain_text_layout.min")
local SpeechLayout = require("speech_layout.min")
local EncounterLayout = require("encounter_layout.min")
local ImageLayout = require("image_layout.min")
local TeleprompterLayout = require("teleprompter_layout.min")
local ACCUM_RESET_MSG = 0x7E -- HaloDeviceBus.accumResetFlag
local function clear_accum_item(item)
for k in pairs(item.chunk_table) do
item.chunk_table[k] = nil
end
item.size = 0
item.recv_bytes = 0
item.num_chunks = 0
end
local function is_interrupt(err)
return type(err) == 'string' and string.find(err, 'interrupted$') ~= nil
end
local function send_data_ack()
while true do
local ok, err = pcall(frame.bluetooth.send, '\x01\x00\x00')
if ok then
break
end
if is_interrupt(err) then
error(err, 0)
end
frame.sleep(0.0025)
end
end
local function guarded_data_accum(raw)
local msg_flag = string.byte(raw, 1)
if msg_flag == ACCUM_RESET_MSG then
local target = string.byte(raw, 4)
local item = target and data.app_data_accum[target]
if item ~= nil and item.chunk_table ~= nil then
clear_accum_item(item)
end
send_data_ack()
return
end
data.update_app_data_accum(raw)
local item = data.app_data_accum[msg_flag]
if item ~= nil and item.num_chunks ~= nil and item.num_chunks > 0 and
item.recv_bytes > item.size then
print('ACCUM:overshoot flag=' .. tostring(msg_flag) .. ' reset')
clear_accum_item(item)
end
end
frame.bluetooth.receive_callback(guarded_data_accum)
local PKG_VERSION = "373e5f73"
local SCRIPT_VERSION = "ALWAYS_UPDATE" -- app_version.VERSION
local IS_FRAME = frame.HARDWARE_VERSION == "Frame"
local IS_HALO = not IS_FRAME
local EXPOSURE_NUMBER = 10
local last_print_time = 0
local last_msg_time = 0
local listening = false
local recording = false
local last_batt_update = 0
local last_charge_poll = 0
local last_charging = false
local charging_confirm_count = 0
local charging_hold = false
local charging_auto_sleep_armed = true
local CHARGE_POLL_INTERVAL_SEC = 2
local BATT_REPORT_INTERVAL_SEC = 120
local BATTERY_STATUS_MSG = 0x0C
local sleep_started = false
local disconnected = false
local disconnected_time = 0
local last_auto_exp = 0
local photo_status = 'idle' -- 'idle', 'capturing', 'waking', 'processing', 'sending'
local photo_capture_started_at = 0
local PHOTO_PROCESSING_TIMEOUT_SEC = 5
local photo_wake_started_at = 0
local PHOTO_WAKE_TIMEOUT_SEC = 2
local capture_settings = nil
local num_exposures = 0
local halo_speaker_volume = 100 -- matches app default of 100% (halo_volume_provider._defaultValue = 1.0)
local halo_speaker_gain = 3 -- low drive against vibration; phone may set 12 via 0x73 A/B
local halo_speaker_budget = 50
local halo_speaker_started = false
local avatar_card_showing = false
local ui = TextLayout:new()
local current_layout_code = 1
local _pan_x_current, _pan_y_current = frame.display.get_pan()
_pan_x_current = _pan_x_current or 0
_pan_y_current = _pan_y_current or 0
local _pending_pan_x = _pan_x_current
frame.display.set_pan(_pan_x_current, _pan_y_current)
local MTU = frame.bluetooth.max_length() - 1 -- leave 1 byte for flag
if MTU % 2 == 1 then MTU = MTU - 1 end -- make even for audio samples
local DELAY_PER_PACKET = 0.01 -- UI refresh rate now also
local LC3_FRAME_BYTES = 40
local BLE_PACKET_PAYLOAD = 240
local function ble_packet_payload()
return math.min(frame.bluetooth.max_length() - 1, BLE_PACKET_PAYLOAD)
end
local function lc3_aligned_mtu()
local max_payload = ble_packet_payload()
local aligned = (max_payload // LC3_FRAME_BYTES) * LC3_FRAME_BYTES
if aligned < LC3_FRAME_BYTES then
return LC3_FRAME_BYTES
end
return aligned
end
local AUDIO_BURST_MAX = 10
local MESSAGE_RESPONSE_MSG = 0x20
local HOLD_RESPONSE_FLAG = 0x23
local DATA_MSG = 0x22
local TAP_SUBS_FLAG = 0x10
local CHECK_FW_VERSION_FLAG = 0x16
local CHECK_SCRIPT_VERSION_FLAG = 0x17
local START_LISTENING_FLAG = 0x11
local STOP_LISTENING_FLAG = 0x12
local START_RECORDING_FLAG = 0x18
local STOP_RECORDING_FLAG = 0x19
local STOP_TAP_FLAG = 0x13
local CAPTURE_MSG = 0x14
local START_PLAYBACK_FLAG = 0x40
local STOP_PLAYBACK_FLAG = 0x41
local STANDBY_MSG = 0x42
local HALO_SPEAKER_VOLUME_BASE_FLAG = 0x80
local HALO_SPEAKER_VOLUME_MAX_FLAG = 0xE4
local PAN_X_BASE_FLAG = 0x63
local PAN_Y_BASE_FLAG = 0xE5
local GET_PAN_FLAG = 0xFA
local TSB_MSG = 0x50
local CLEAR_TSB_MSG = 0x51
local ISB_MSG = 0x52
local CLEAR_ISB_MSG = 0x53
local AVATAR_CACHE_MSG = 0x54
local SHOW_AVATAR_MSG = 0x55
local XP_BURST_MSG = 0x56
local IMU_READ_MSG = 0x57
local HALO_TEXT_MSG = { SCRIPT = 0x58, CURSOR = 0x59, CAPTIONS = 0x5A }
local SET_LAYOUT_MSG = 0x60
local SPEECH_WAVE_MSG = 0x70
local LIGHT_STATUS_MSG = 0x71
local DISPLAY_POWER_SAVE_MSG = 0x72
local SPEAKER_GAIN_MSG = 0x73
local SPEAKER_BUDGET_MSG = 0x74
local HUD_FONT_MSG = 0x75
local MIC_GAIN_MSG = 0x76
local AEC_TUNE_MSG = 0x77
local state = {}
local AUDIO_DATA_NON_FINAL_MSG = 0x05
local AUDIO_DATA_FINAL_MSG = 0x06
local TAP_EVENT_FLAG = 0x09
local CLICK_EVENT_FLAG = 0x0B
local KEEPALIVE_FLAG = 0xFE
local KEEPALIVE_SOURCE_TIMEOUT = 0
local KEEPALIVE_SOURCE_AAD = 1
local KEEPALIVE_SOURCE_BUTTON = 2
local KEEPALIVE_SOURCE_TAP = 3
local KEEPALIVE_SOURCE_BT = 4
local KEEPALIVE_SOURCE_CHARGER = 5
local function keepalive_source_byte(source)
if source == 'timeout' then
return KEEPALIVE_SOURCE_TIMEOUT
end
if source == 'microphone' then
return KEEPALIVE_SOURCE_AAD
end
if source == 'button' then
return KEEPALIVE_SOURCE_BUTTON
end
return KEEPALIVE_SOURCE_BT
end
local function send_keepalive(source)
local src_byte = keepalive_source_byte(source)
pcall(send_data, string.char(KEEPALIVE_FLAG, src_byte))
end
local AAD_THRESHOLD_DB = 85
local AAD_SILENT_PERIOD_MS = 1000
local STANDBY_HEARTBEAT_SEC = 15
local AAD_ARM_SETTLE_SEC = 0.25
local AAD_DISARM_SETTLE_SEC = 0.35
local PREMATURE_AAD_SETTLE_SEC = 1.0
local function is_spurious_aad_wake(elapsed_sec)
return elapsed_sec < PREMATURE_AAD_SETTLE_SEC
end
local function on_aad_detected()
end
local function disarm_aad()
pcall(frame.microphone.aad_callback, nil)
end
local function configure_aad_for_standby(label)
if not IS_HALO then
return false
end
local ok, err = pcall(
frame.microphone.aad_callback,
on_aad_detected,
AAD_THRESHOLD_DB,
AAD_SILENT_PERIOD_MS
)
if ok then
return true
end
return false
end
local function is_aad_wakeup_source(source)
return source == 'microphone'
end
local function is_tap_or_imu_wakeup_source(source)
return source == 'imu'
end
local function is_button_wakeup_source(source)
return source == 'button'
end
local DISPLAY_WAKE_ATTEMPTS = 8
local DISPLAY_WAKE_RETRY_S = 0.03
local display_in_power_save = false
local DISPLAY_OWNER_NONE = 'none'
local DISPLAY_OWNER_TTS_AB = 'tts_ab'
local DISPLAY_OWNER_STANDBY = 'standby'
local display_owner = DISPLAY_OWNER_NONE
local function ensure_display_awake()
for attempt = 1, DISPLAY_WAKE_ATTEMPTS do
local pcall_ok, err = pcall(frame.display.power_save, false)
if pcall_ok then
display_in_power_save = false
if IS_HALO then
local got_ok, saved = pcall(frame.display.brightness)
if not got_ok or saved ~= 50 then
pcall(frame.display.brightness, 50)
end
else
pcall(frame.display.show)
end
return true
end
if is_interrupt(err) then
error(err, 0)
end
print('Display power_save error (attempt ' .. attempt .. '): ' .. tostring(err))
frame.sleep(DISPLAY_WAKE_RETRY_S)
end
print('DISPLAY_WAKE_FAIL')
return false
end
local function display_sleep(owner)
if not IS_HALO then
return
end
display_owner = owner
pcall(frame.display.clear)
pcall(frame.display.power_save, true)
display_in_power_save = true
end
local function display_wake(owner)
if not IS_HALO then
return true
end
local ok = ensure_display_awake()
if ok then
display_owner = owner
end
return ok
end
local function render_wake_layout()
for attempt = 1, 3 do
ui:invalidate()
ui:update()
ui:render()
local show_ok, show_err = pcall(frame.display.show)
if show_ok then
return true
end
if is_interrupt(show_err) then
error(show_err, 0)
end
print('Display show error (attempt ' .. attempt .. '): ' .. tostring(show_err))
frame.sleep(DISPLAY_WAKE_RETRY_S)
end
return false
end
local MIC_WAKE_LC3_WARMUP_SEC = 0.70
local MIC_WAKE_PREKEEPALIVE_BURSTS = 24
local MIC_WAKE_PREKEEPALIVE_MIN_PACKETS = 6
local MIC_WAKE_PUMP_BUDGET_SEC = 0.65
local function pump_mic_lc3_after_warmup()
if not listening then
return 0
end
local audio_mtu = lc3_aligned_mtu()
local packets = 0
local warmup_deadline = frame.time.utc() + MIC_WAKE_LC3_WARMUP_SEC
while frame.time.utc() < warmup_deadline do
local audio_data = frame.microphone.read(audio_mtu)
if audio_data ~= nil and audio_data ~= '' then
send_data(string.char(AUDIO_DATA_NON_FINAL_MSG) .. audio_data)
packets = packets + 1
break
end
frame.sleep(0.01)
end
if packets == 0 then
return 0
end
local deadline = frame.time.utc() + MIC_WAKE_PUMP_BUDGET_SEC
local function pump_one()
if frame.time.utc() >= deadline then
return false
end
local audio_data = frame.microphone.read(audio_mtu)
if audio_data == nil then
return false
end
if audio_data ~= '' then
send_data(string.char(AUDIO_DATA_NON_FINAL_MSG) .. audio_data)
packets = packets + 1
end
return true
end
for _ = 1, MIC_WAKE_PREKEEPALIVE_BURSTS do
if packets >= MIC_WAKE_PREKEEPALIVE_MIN_PACKETS and frame.time.utc() >= deadline then
break
end
if not pump_one() then
frame.sleep(0.01)
end
end
while packets < MIC_WAKE_PREKEEPALIVE_MIN_PACKETS and frame.time.utc() < deadline do
if not pump_one() then
frame.sleep(0.01)
end
end
return packets
end
local pending_post_standby_ui = false
local pending_post_standby_disconnected = false
local function wake_panel_for_content()
if not IS_HALO then
return
end
if display_in_power_save and display_owner == DISPLAY_OWNER_TTS_AB then
return
end
if display_in_power_save and display_owner == DISPLAY_OWNER_STANDBY then
return
end
if display_in_power_save then
display_wake(DISPLAY_OWNER_NONE)
else
display_owner = DISPLAY_OWNER_NONE
end
if ui and ui.invalidate then
ui:invalidate()
end
end
local function ensure_speech_layout()
if display_owner == DISPLAY_OWNER_TTS_AB or display_owner == DISPLAY_OWNER_STANDBY then
return
end
if avatar_card_showing and ui:is("EncounterLayout") then
return
end
if ui:is("TeleprompterLayout") or ui:is("CaptionsLayout") then
return
end
wake_panel_for_content()
if IS_HALO and display_in_power_save then
display_wake(DISPLAY_OWNER_NONE)
end
if ui:is("SpeechLayout") then
ui:invalidate()
if IS_HALO and not display_in_power_save then
ui:render()
end
return
end
if IS_HALO then
if ui.body then
frame.display.rect(ui.body.x, ui.body.y, ui.body.w, ui.body.h, 0x000000, true)
end
if ui.image then
frame.display.rect(ui.image.x, ui.image.y, ui.image.w, ui.image.h, 0x000000, true)
end
end
if ui:is("TextLayout") then
if ui.body and ui.body.clear_text then ui.body:clear_text() end
collectgarbage()
elseif ui:is("EncounterLayout") then
if ui.body and ui.body.clear_text then ui.body:clear_text() end
if ui.image then ui.image:clear_lines() end
collectgarbage()
elseif ui:is("ImageLayout") then
ui.image:clear_lines()
collectgarbage()
end
ui = SpeechLayout:new()
avatar_card_showing = false
current_layout_code = 2
ui:clear()
ui:invalidate()
if not (IS_HALO and display_in_power_save) then
ui:render()
if not IS_HALO then
frame.display.show()
end
end
collectgarbage()
end
local function apply_post_standby_ui(connected)
if connected then
ui = TextLayout:new()
current_layout_code = 1
ui.header:set_disconnected(false)
state[TSB_MSG] = nil
state[ISB_MSG] = nil
else
ui = PlainTextLayout:new()
ui.header:set_disconnected(true)
ui.body:set_text("disconnected")
end
local awake = display_wake(DISPLAY_OWNER_NONE)
local rendered = false
if awake then
rendered = render_wake_layout()
end
if rendered and awake then
print('Wake layout ready')
elseif not awake then
print('DISPLAY_WAKE_FAIL')
end
end
local MIC_GAIN_DEFAULT = 3
local MIC_WAKE_CFG = {
encoder = 'lc3',
sample_rate = 16000,
duration = 1000,
bitrate = 32000,
gain = MIC_GAIN_DEFAULT,
aec = true,
voice = true,
}
local MIC_PCM_REC_CFG = {
sample_rate = 16000,
bit_depth = 16,
gain = MIC_GAIN_DEFAULT,
}
local PREWAKE_READ_BYTES = 16
local PREWAKE_READ_TIMEOUT_SEC = 2.0
local PREWAKE_READ_POLL_SEC = 0.001
local function poll_first_mic_chunk_after_start(t0)
local deadline = t0 + PREWAKE_READ_TIMEOUT_SEC
while frame.time.utc() < deadline do
local chunk = frame.microphone.read(PREWAKE_READ_BYTES)
if chunk ~= nil and chunk ~= '' then
return chunk
end
frame.sleep(PREWAKE_READ_POLL_SEC)
end
return nil
end
local function enable_firmware_aec()
pcall(frame.microphone.aec, true)
pcall(frame.microphone.voice, true)
end
local function start_mic_after_wake()
local retry_until = frame.time.utc() + 0.25
local attempt = 0
while frame.time.utc() < retry_until do
attempt = attempt + 1
local ok, err = pcall(frame.microphone.start, MIC_WAKE_CFG)
if ok then
enable_firmware_aec()
end
if ok then
return true, attempt
end
if is_interrupt(err) then
error(err, 0)
end
frame.sleep(0.01)
end
return false, attempt
end
local function handle_click()
print("CLICK")
send_data(string.char(CLICK_EVENT_FLAG)..'\x01')
end
local function handle_long_click()
print("LONG CLICK")
send_data(string.char(CLICK_EVENT_FLAG)..'\x03')
end
local function configure_button_callbacks(label)
if not IS_HALO then
return false
end
local ok, err = pcall(function()
frame.button.single(handle_click)
frame.button.long(handle_long_click)
end)
if ok then
return true
end
return false
end
local parsers = {}
parsers[DATA_MSG] = code.parse_code
parsers[CAPTURE_MSG] = camera.parse_capture_settings
parsers[SPEECH_WAVE_MSG] = code.parse_code
parsers[TSB_MSG] = text_sprite_block.parse_text_sprite_block
parsers[CLEAR_TSB_MSG] = code.parse_code
parsers[ISB_MSG] = image_sprite_block.parse_image_sprite_block
parsers[CLEAR_ISB_MSG] = code.parse_code
parsers[AVATAR_CACHE_MSG] = image_sprite_block.parse_image_sprite_block
local function parse_utf8_text(raw)
if raw == nil then
return { text = '' }
end
return { text = raw }
end
parsers[SHOW_AVATAR_MSG] = parse_utf8_text
parsers[XP_BURST_MSG] = parse_utf8_text
parsers[IMU_READ_MSG] = code.parse_code
parsers[HALO_TEXT_MSG.SCRIPT] = function(raw)
if raw == nil or #raw < 2 then
return { font = 16, rows = 4, text = '' }
end
return { font = string.byte(raw, 1), rows = string.byte(raw, 2), text = string.sub(raw, 3) }
end
parsers[HALO_TEXT_MSG.CAPTIONS] = function(raw)
if raw == nil or #raw < 7 then
return { font = 0 }
end
local s = {
font = string.byte(raw, 1), x = string.byte(raw, 2), y = string.byte(raw, 3),
w = string.byte(raw, 4), h = string.byte(raw, 5), lh = string.byte(raw, 6),
lines = {},
}
local i = 8
for _ = 1, string.byte(raw, 7) do
if i + 1 > #raw then
break
end
local kind, len = string.byte(raw, i), string.byte(raw, i + 1)
s.lines[#s.lines + 1] = { kind, string.sub(raw, i + 2, i + 1 + len) }
i = i + 2 + len
end
return s
end
parsers[HALO_TEXT_MSG.CURSOR] = function(raw)
if raw == nil or #raw < 2 then
return { index = 0 }
end
return { index = string.byte(raw, 1) * 256 + string.byte(raw, 2) }
end
parsers[SET_LAYOUT_MSG] = code.parse_code
parsers[STANDBY_MSG] = code.parse_code
local function parse_hud_chrome(raw)
if raw == nil or #raw < 1 then
return { capturing_dot = false, text = '' }
end
local capturing = (string.byte(raw, 1) == 1)
local text = ''
if #raw > 1 then
text = string.sub(raw, 2)
end
return { capturing_dot = capturing, text = text }
end
parsers[LIGHT_STATUS_MSG] = parse_hud_chrome
parsers[DISPLAY_POWER_SAVE_MSG] = code.parse_code
parsers[SPEAKER_GAIN_MSG] = code.parse_code
parsers[MIC_GAIN_MSG] = code.parse_code
parsers[AEC_TUNE_MSG] = code.parse_code
parsers[SPEAKER_BUDGET_MSG] = code.parse_code
parsers[HUD_FONT_MSG] = code.parse_code
local function send_data(data)
local try_until = frame.time.utc() + 2
while frame.time.utc() < try_until do
local ok, err = pcall(frame.bluetooth.send, data)
if ok then
return
end
if is_interrupt(err) then
error(err, 0)
end
end
end
local function camera_wakes_async()
return frame.camera.is_awake ~= nil
end
local function camera_sleep()
pcall(frame.camera.power_save, true)
end
local function is_battery_charging()
if not frame.battery_charging then
return false
end
local ok, charging = pcall(frame.battery_charging)
if not ok then
return false
end
return charging == true
end
local function send_batt_report()
local level = 0
local ok, v = pcall(frame.battery_level)
if ok and type(v) == 'number' then
level = math.floor(v)
if level < 0 then
level = 0
end
if level > 100 then
level = 100
end
end
local charging = 0
if is_battery_charging() then
charging = 1
end
send_data(string.char(BATTERY_STATUS_MSG, level, charging))
last_batt_update = frame.time.utc()
return last_batt_update
end
local function send_halo_batt_if_elapsed(last, interval)
local t = frame.time.utc()
if (last == 0) or ((t - last) > interval) then
return send_batt_report()
end
return last
end
local function run_auto_exp(prev, interval)
local t = frame.time.utc()
if ((prev == 0) or ((t - prev) > interval)) then
camera.run_auto_exposure()
num_exposures = num_exposures + 1
return t
else
return prev
end
end
local charging_hold_deferred_items = {}
local function request_fast_link()
if frame.bluetooth.connection_interval then
pcall(frame.bluetooth.connection_interval, 15)
end
end
local function halo_eui()
local ok, eui = pcall(frame.get_eui)
if ok and type(eui) == "string" then
return eui
end
return ""
end
local function send_version_reply(code_byte)
if code_byte == CHECK_FW_VERSION_FLAG then
request_fast_link()
send_data(string.char(CHECK_FW_VERSION_FLAG) .. "f_v:" .. frame.FIRMWARE_VERSION .. "|a_v:" .. app_version.VERSION .. "|p_v:" .. PKG_VERSION .. "|eui:" .. halo_eui())
elseif code_byte == CHECK_SCRIPT_VERSION_FLAG then
send_data(string.char(CHECK_SCRIPT_VERSION_FLAG) .. "A_" .. app_version.VERSION .. "|P_" .. PKG_VERSION)
end
end
local function answer_probes_in_charging_hold()
local items = data.process_raw_items()
local connect_probe = false
for i = 1, #items do
local raw = items[i][2]
local code_byte = nil
if items[i][1] == DATA_MSG and raw ~= nil and #raw >= 1 then
code_byte = string.byte(raw, 1)
end
if code_byte == CHECK_FW_VERSION_FLAG or code_byte == CHECK_SCRIPT_VERSION_FLAG then
local ok, err = pcall(send_version_reply, code_byte)
if not ok and is_interrupt(err) then
error(err, 0)
end
if code_byte == CHECK_FW_VERSION_FLAG then
connect_probe = true
end
else
charging_hold_deferred_items[#charging_hold_deferred_items + 1] = items[i]
end
end
return connect_probe
end
local function enter_standby(listen_on_wake)
disarm_aad()
if listening or recording then
pcall(frame.microphone.stop)
while frame.microphone.read(200) ~= nil do end
if not listen_on_wake then
pcall(send_data, string.char(AUDIO_DATA_FINAL_MSG))
end
end
listening = false
recording = false
if IS_HALO and halo_speaker_started then
pcall(frame.speaker.stop)
halo_speaker_started = false
end
display_sleep(DISPLAY_OWNER_STANDBY)
photo_status = 'idle'
capture_settings = nil
camera_sleep()
if IS_HALO and is_battery_charging() then
charging_hold = true
listen_on_wake = false
send_batt_report()
end
if charging_hold then
print('Entering charging standby')
else
print('Entering standby')
end
state[TSB_MSG] = nil
state[ISB_MSG] = nil
local function finish_standby_wake(source)
disarm_aad()
configure_button_callbacks('post-wake')
if frame.bluetooth.is_connected() then
if listen_on_wake then
send_keepalive(source)
local t_mic_start = frame.time.utc()
local mic_ok = start_mic_after_wake()
if mic_ok then
listening = true
local prewake_chunk = poll_first_mic_chunk_after_start(t_mic_start)
if prewake_chunk ~= nil and prewake_chunk ~= '' then
send_data(string.char(AUDIO_DATA_NON_FINAL_MSG) .. prewake_chunk)
end
pump_mic_lc3_after_warmup()
end
else
send_keepalive(source)
end
pending_post_standby_ui = true
pending_post_standby_disconnected = false
else
pending_post_standby_ui = true
pending_post_standby_disconnected = true
end
end
if IS_HALO then
while true do
local standby_at = frame.time.utc()
disarm_aad()
if not charging_hold then
frame.sleep(AAD_DISARM_SETTLE_SEC)
configure_aad_for_standby('pre-sleep')
frame.sleep(AAD_ARM_SETTLE_SEC)
end
local ok, err = pcall(frame.standby, STANDBY_HEARTBEAT_SEC)
if not ok then
disarm_aad()
if is_interrupt(err) then
error(err, 0)
end
print('Standby error: ' .. tostring(err))
return
end
local source = frame.wakeup_source and frame.wakeup_source() or 'unknown'
if source ~= 'timeout' then
print('Standby wake raw source: ' .. tostring(source))
end
local plugged = is_battery_charging()
if charging_hold then
if is_aad_wakeup_source(source) or is_tap_or_imu_wakeup_source(source) then
disarm_aad()
frame.sleep(AAD_DISARM_SETTLE_SEC)
elseif source == 'timeout' then
if plugged then
send_keepalive('timeout')
send_batt_report()
frame.sleep(AAD_DISARM_SETTLE_SEC)
else
send_keepalive('timeout')
send_batt_report()
frame.sleep(AAD_DISARM_SETTLE_SEC)
end
elseif is_button_wakeup_source(source) then
charging_auto_sleep_armed = false
charging_hold = false
finish_standby_wake(source)
break
else
send_keepalive('timeout')
frame.sleep(AAD_DISARM_SETTLE_SEC)
if answer_probes_in_charging_hold() then
charging_hold = false
finish_standby_wake('ble')
break
end
end
elseif is_aad_wakeup_source(source) then
local elapsed = frame.time.utc() - standby_at
if is_spurious_aad_wake(elapsed) then
disarm_aad()
frame.sleep(AAD_DISARM_SETTLE_SEC)
else
finish_standby_wake(source)
break
end
elseif source == 'timeout' then
if plugged then
if not charging_hold then
charging_hold = true
print('Entering charging standby')
end
disarm_aad()
send_keepalive('timeout')
send_batt_report()
frame.sleep(AAD_DISARM_SETTLE_SEC)
elseif frame.bluetooth.is_connected() and not listen_on_wake then
finish_standby_wake('ble')
break
else
send_keepalive('timeout')
last_batt_update = send_halo_batt_if_elapsed(last_batt_update, BATT_REPORT_INTERVAL_SEC)
frame.sleep(AAD_DISARM_SETTLE_SEC)
end
elseif is_tap_or_imu_wakeup_source(source) then
disarm_aad()
frame.sleep(AAD_DISARM_SETTLE_SEC)
else
finish_standby_wake(source)
break
end
end
else
local ok, err = pcall(frame.sleep)
if not ok and is_interrupt(err) then
error(err, 0)
end
end
end
local function maybe_enter_charging_standby()
if not IS_HALO then
return
end
if photo_status ~= 'idle' then
return
end
local t = frame.time.utc()
if last_charge_poll ~= 0 and (t - last_charge_poll) < CHARGE_POLL_INTERVAL_SEC then
return
end
last_charge_poll = t
local charging = is_battery_charging()
if charging ~= last_charging then
send_batt_report()
end
if charging then
if last_charging then
charging_confirm_count = charging_confirm_count + 1
else
charging_confirm_count = 1
end
last_charging = true
if charging_auto_sleep_armed and charging_confirm_count >= 2
and not frame.bluetooth.is_connected() then
charging_hold = true
enter_standby(false)
end
else
charging_confirm_count = 0
last_charging = false
charging_hold = false
charging_auto_sleep_armed = true
end
end
local data_handlers = {
[TAP_SUBS_FLAG] = function()
configure_button_callbacks('phone')
end,
[STOP_TAP_FLAG] = function()
if IS_HALO then
frame.button.single(nil)
frame.button.long(nil)
end
end,
[START_LISTENING_FLAG] = function()
listening = true
print("Starting microphone (AI/WW), LC3 16kHz/32kbps, MTU: " .. frame.bluetooth.max_length())
if not recording then
local mic_ok = pcall(frame.microphone.start, MIC_WAKE_CFG)
if mic_ok then
enable_firmware_aec()
end
end
end,
[STOP_LISTENING_FLAG] = function()
print("Stopping microphone (AI)")
listening = false
if not recording then
pcall(frame.microphone.stop)
while frame.microphone.read(200) ~= nil do end
end
end,
[START_RECORDING_FLAG] = function()
recording = true
print("Starting microphone (Miniapp), MTU: " .. frame.bluetooth.max_length())
if listening then
print("[MIC] Switching from LC3 (AI) to PCM (recording) while listening")
pcall(frame.microphone.stop)
pcall(frame.microphone.start, MIC_PCM_REC_CFG)
else
pcall(frame.microphone.start, MIC_PCM_REC_CFG)
end
end,
[STOP_RECORDING_FLAG] = function()
print("Stopping microphone (Miniapp)")
recording = false
if listening then
print("[MIC] Switching from PCM (recording) back to LC3 (AI) while listening")
pcall(frame.microphone.stop)
if pcall(frame.microphone.start, MIC_WAKE_CFG) then
enable_firmware_aec()
end
else
pcall(frame.microphone.stop)
end
end,
[START_PLAYBACK_FLAG] = function()
if IS_HALO then
if frame.speaker.stats then
local ok_s, st = pcall(frame.speaker.stats, true)
if ok_s and st then
print('SPKSTATS ble=' .. tostring(st.ble_bytes)
.. ' rej=' .. tostring(st.ble_rejected_bytes)
.. ' dec=' .. tostring(st.frames_decoded)
.. ' plc=' .. tostring(st.frames_plc)
.. ' mut=' .. tostring(st.frames_muted)
.. ' play=' .. tostring(st.blocks_played)
.. ' drop=' .. tostring(st.frames_dropped_stop)
.. ' wf=' .. tostring(st.frames_write_failed)
.. ' mis=' .. tostring(st.bytes_misaligned))
end
end
print("starting Halo speaker playback")
halo_speaker_started = true
pcall(frame.speaker.start, {encoder="lc3", sample_rate=16000, channels=1, duration=1000, bitrate=32000, volume=halo_speaker_volume, gain=halo_speaker_gain, budget=halo_speaker_budget})
ensure_speech_layout()
end
end,
[STOP_PLAYBACK_FLAG] = function()
if IS_HALO then
print("Stopping Halo speaker playback")
halo_speaker_started = false
pcall(frame.speaker.stop)
end
end,
[CHECK_FW_VERSION_FLAG] = function()
send_version_reply(CHECK_FW_VERSION_FLAG)
last_batt_update = 0
end,
[CHECK_SCRIPT_VERSION_FLAG] = function()
send_version_reply(CHECK_SCRIPT_VERSION_FLAG)
end,
[HOLD_RESPONSE_FLAG] = function()
print("HOLD FOR RESPONSE")
end,
[GET_PAN_FLAG] = function()
local x, y = frame.display.get_pan()
if x == 0 and y == 0 then
x = _pan_x_current
y = _pan_y_current
end
print("get_pan:"..x..","..y)
end,
}
local handlers = {}
handlers[DATA_MSG] = function(parsed_data)
local code_byte = parsed_data.value
if IS_HALO and code_byte >= HALO_SPEAKER_VOLUME_BASE_FLAG and code_byte <= HALO_SPEAKER_VOLUME_MAX_FLAG then
halo_speaker_volume = code_byte - HALO_SPEAKER_VOLUME_BASE_FLAG
if halo_speaker_started then
pcall(frame.speaker.start, {encoder="lc3", sample_rate=16000, channels=1, duration=1000, bitrate=32000, volume=halo_speaker_volume, gain=halo_speaker_gain, budget=halo_speaker_budget})
end
elseif code_byte >= PAN_X_BASE_FLAG and code_byte <= PAN_X_BASE_FLAG + 20 then
_pending_pan_x = (code_byte - PAN_X_BASE_FLAG) * 5 - 50
elseif code_byte >= PAN_Y_BASE_FLAG and code_byte <= PAN_Y_BASE_FLAG + 20 then
local py = (code_byte - PAN_Y_BASE_FLAG) * 5 - 50
frame.display.set_pan(_pending_pan_x, py)
_pan_x_current = _pending_pan_x
_pan_y_current = py
print("pan:".._pending_pan_x..","..py)
ui:invalidate()
else
local h = data_handlers[code_byte]
if h then
h()
else
print("Warning: Unknown DATA_MSG code: " .. tostring(code_byte))
end
end
end
handlers[CAPTURE_MSG] = function(parsed_data)
print("CAPTURE REQUEST")
wake_panel_for_content()
num_exposures = 0
if photo_status ~= 'idle' then
print("Previous photo still in progress, ignoring new capture request")
else
photo_status = 'capturing'
capture_settings = parsed_data
end
end
local function apply_hud_chrome(parsed_data)
local t = parsed_data.text or ''
wake_panel_for_content()
if ui.header and ui.header.set_recording then
ui.header:set_recording(false)
end
local is_capturing_text = (t ~= '' and string.sub(t, 1, 20) == "Capturing for memory")
if ui.bg and ui.bg.set_breathing then
ui.bg:set_breathing(is_capturing_text)
end
local target = ui.status or (ui.body and ui.body.set_text and ui.body)
if target then
if t == '' then
target:clear_text()
else
target:set_text(t)
end
ui:invalidate()
end
end
local function switch_layout(layout_code)
avatar_card_showing = false
wake_panel_for_content()
if IS_HALO and display_in_power_save then
display_wake(DISPLAY_OWNER_NONE)
end
if IS_HALO then
if ui.body then
frame.display.rect(ui.body.x, ui.body.y, ui.body.w, ui.body.h, 0x000000, true)
end
if ui.status then
frame.display.rect(ui.status.x, ui.status.y, ui.status.w, ui.status.h, 0x000000, true)
end
if ui.image then
frame.display.rect(ui.image.x, ui.image.y, ui.image.w, ui.image.h, 0x000000, true)
end
end
if ui:is("TextLayout") then
if ui.body and ui.body.clear_text then ui.body:clear_text() end
collectgarbage()
elseif ui:is("SpeechLayout") then
if ui.status and ui.status.clear_text then ui.status:clear_text() end
collectgarbage()
elseif ui:is("EncounterLayout") then
if ui.body and ui.body.clear_text then ui.body:clear_text() end
if ui.image then ui.image:clear_lines() end
collectgarbage()
elseif ui:is("ImageLayout") then
ui.image:clear_lines()
collectgarbage()
end
if layout_code == 1 then
ui = TextLayout:new()
elseif layout_code == 2 then
ui = SpeechLayout:new()
elseif layout_code == 3 then
ui = EncounterLayout:new()
elseif layout_code == 4 then
ui = ImageLayout:new()
elseif layout_code == 6 then
ui = ImageLayout:new(true)
elseif layout_code == 7 then
ui = TeleprompterLayout:new()
elseif layout_code == 8 then
ui = require("captions_layout.min"):new()
else
print("Warning: Received unknown layout code: " .. tostring(layout_code) .. ". Ignoring.")
return false
end
current_layout_code = layout_code
ui:clear()
ui:invalidate()
if layout_code == 2 and not (IS_HALO and display_in_power_save) then
ui:render()
if not IS_HALO then
frame.display.show()
end
end
collectgarbage()
return true
end
handlers[SET_LAYOUT_MSG] = function(parsed_data)
local layout_code = parsed_data.value
if layout_code == 5 then
layout_code = 1
end
if layout_code == current_layout_code then return end
switch_layout(layout_code)
end
local avatar_cache = nil
handlers[AVATAR_CACHE_MSG] = function(parsed_data)
if parsed_data == nil then
return
end
local isb = parsed_data
if isb.current_sprite_index > 0 and isb.active_sprites == isb.total_sprites then
avatar_cache = { sprites = isb.sprites, line_height = isb.sprite_line_height }
state[AVATAR_CACHE_MSG] = nil
collectgarbage()
print("AVC:ok")
end
end
handlers[SHOW_AVATAR_MSG] = function(parsed_data)
if avatar_cache == nil then
print("AVC:none")
return
end
if current_layout_code ~= 3 then
if not switch_layout(3) then
return
end
else
wake_panel_for_content()
if ui.image then ui.image:clear_lines() end
if ui.body and ui.body.clear_text then ui.body:clear_text() end
end
local lines = {}
for i, strip in pairs(avatar_cache.sprites) do
lines[i] = strip
end
ui.image:set_lines(lines, avatar_cache.line_height)
local t = (parsed_data and parsed_data.text) or ''
t = string.gsub(t, '^%s+', '')
t = string.gsub(t, '%s+$', '')
if t ~= '' and ui.body and ui.body.set_text then
ui.body:set_text(t)
end
if ui.bg and ui.bg.invalidate then
ui.bg:invalidate()
end
ui:invalidate()
if not (IS_HALO and display_in_power_save) then
ui:render()
if not IS_HALO then
frame.display.show()
end
end
avatar_card_showing = true
print("AVC:shown")
end
handlers[XP_BURST_MSG] = function(parsed_data)
if not IS_HALO then
return
end
local t = (parsed_data and parsed_data.text) or ''
wake_panel_for_content()
if display_in_power_save then
display_wake(DISPLAY_OWNER_NONE)
end
XpCoin.start(t)
end
handlers[HALO_TEXT_MSG.SCRIPT] = function(parsed_data)
if not IS_HALO then
return
end
local text = (parsed_data and parsed_data.text) or ''
if not string.find(text, '%S') then
if ui:is("TeleprompterLayout") then
switch_layout(1)
end
print("TELEPROMPTER:0")
return
end
if not ui:is("TeleprompterLayout") then
switch_layout(7)
end
local count = ui.body:set_script(text, parsed_data.font, parsed_data.rows)
print("TELEPROMPTER:" .. tostring(count))
end
handlers[HALO_TEXT_MSG.CAPTIONS] = function(screen)
if not IS_HALO then
return
end
if screen.font == 0 then
if ui:is("CaptionsLayout") then
switch_layout(1)
end
return
end
if not ui:is("CaptionsLayout") then
switch_layout(8)
end
ui.body:set_screen(screen)
end
handlers[HALO_TEXT_MSG.CURSOR] = function(parsed_data)
if ui:is("TeleprompterLayout") then
ui.body:set_cursor(parsed_data.index or 0)
end
end
handlers[IMU_READ_MSG] = function(parsed_data)
local action = (parsed_data and parsed_data.value) or 0
local ok, reading = pcall(function()
if action == 1 then
local r = frame.imu.raw()
local a, c = r.accelerometer, r.compass
return string.format(
'{"accelerometer":{"x":%.0f,"y":%.0f,"z":%.0f},"compass":{"x":%.0f,"y":%.0f,"z":%.0f}}',
a.x, a.y, a.z, c.x, c.y, c.z)
end
local d = frame.imu.direction()
return string.format('{"pitch":%.2f,"roll":%.2f,"heading":%.2f}',
d.pitch, d.roll, d.heading)
end)
if ok then
print('IMU:' .. reading)
else
print('IMU:error ' .. tostring(reading))
end
end
handlers[SPEECH_WAVE_MSG] = function(parsed_data)
if avatar_card_showing and ui:is("EncounterLayout")
and display_owner ~= DISPLAY_OWNER_TTS_AB
and display_owner ~= DISPLAY_OWNER_STANDBY then
switch_layout(2)
end
if ui:is("SpeechLayout") then
local mode = parsed_data.value or 0
if ui.body and ui.body.set_mode then
ui.body:set_mode(mode)
elseif ui.body and ui.body.speech_wave then
ui.body.speech_wave:set_mode(mode)
end
ui.body:invalidate()
ui:invalidate()
else
print("Warning: Received SPEECH_WAVE_MSG but current layout is " .. tostring(ui.type) .. " not SpeechLayout. Ignoring.")
end
end
handlers[LIGHT_STATUS_MSG] = function(parsed_data)
if IS_HALO and display_in_power_save then
if display_owner == DISPLAY_OWNER_TTS_AB or display_owner == DISPLAY_OWNER_STANDBY then
return
end
end
apply_hud_chrome(parsed_data)
end
handlers[DISPLAY_POWER_SAVE_MSG] = function(parsed_data)
if not IS_HALO then
return
end
if parsed_data.value == 1 then
display_sleep(DISPLAY_OWNER_TTS_AB)
print("Display power_save ON (TTS A/B)")
else
display_wake(DISPLAY_OWNER_NONE)
print("Display power_save OFF (TTS A/B)")
end
end
handlers[HUD_FONT_MSG] = function(parsed_data)
if not IS_HALO then
return
end
local n = parsed_data.value
if n == nil then
return
end
PlainTextView.set_hud_font_size(n)
if ui and ui.body and ui.body.invalidate then
ui.body:invalidate()
ui:invalidate()
end
print("HUD font=" .. tostring(PlainTextView.get_hud_font_size()))
end
handlers[SPEAKER_GAIN_MSG] = function(parsed_data)
if not IS_HALO then
return
end
local g = parsed_data.value
if g == nil then
return
end
if g < 0 then g = 0 end
if g > 12 then g = 12 end
halo_speaker_gain = g
print("Speaker gain=" .. tostring(halo_speaker_gain) .. " (TTS A/B)")
if halo_speaker_started then
pcall(frame.speaker.start, {encoder="lc3", sample_rate=16000, channels=1, duration=1000, bitrate=32000, volume=halo_speaker_volume, gain=halo_speaker_gain, budget=halo_speaker_budget})
end
end
handlers[SPEAKER_BUDGET_MSG] = function(parsed_data)
if not IS_HALO then
return
end
local b = parsed_data.value
if b == nil then
return
end
if b < 10 then b = 10 end
if b > 100 then b = 100 end
halo_speaker_budget = b
print("Speaker budget=" .. tostring(halo_speaker_budget) .. "mA (TTS A/B)")
if halo_speaker_started then
pcall(frame.speaker.start, {encoder="lc3", sample_rate=16000, channels=1, duration=1000, bitrate=32000, volume=halo_speaker_volume, gain=halo_speaker_gain, budget=halo_speaker_budget})
end
end
local AEC_TUNE_DEFAULTS = 0
local AEC_TUNE_0817 = 1
local AEC_TUNE_HALO04 = 2
local AEC_TUNE_0817_VALUES = {
gate_kappa = 0.15, gate_absfloor = 0.5, gate_hang_ms = 1000,
sup_beta = 1.5, sup_floor = 0.1, gate_band_hz = 0, cap_split_hz = 0,
cap_hi_split_hz = 0, rearm_ms = 160,
}
local AEC_TUNE_HALO04_VALUES = {
cap_hi_gcap = 0.051, cap_hi_split_hz = 1000, gate_kappa = 0.40,
steady_gcap = 0.1, sup_floor = 0.1,
}
local function apply_aec_tune(preset)
if not IS_HALO or frame.microphone.aec_tune == nil then
print("AEC tune unsupported (FW " .. tostring(frame.FIRMWARE_VERSION) .. ")")
return
end
local ok, t = pcall(frame.microphone.aec_tune, 'defaults')
local label = "defaults"
if ok and preset == AEC_TUNE_0817 then
label = "0.8.17"
ok, t = pcall(frame.microphone.aec_tune, AEC_TUNE_0817_VALUES)
elseif ok and preset == AEC_TUNE_HALO04 then
label = "halo04-kappa0.40"
ok, t = pcall(frame.microphone.aec_tune, AEC_TUNE_HALO04_VALUES)
end
if not ok then
print("AEC tune failed: " .. tostring(t))
return
end
print("AEC tune=" .. label
.. " gain=" .. tostring(MIC_WAKE_CFG.gain)
.. " gate_kappa=" .. tostring(t.gate_kappa)
.. " gate_absfloor=" .. tostring(t.gate_absfloor)
.. " gate_edge_abs=" .. tostring(t.gate_edge_abs)
.. " rearm_ms=" .. tostring(t.rearm_ms))
end
handlers[AEC_TUNE_MSG] = function(parsed_data)
apply_aec_tune(parsed_data.value)
end
handlers[MIC_GAIN_MSG] = function(parsed_data)
if not IS_HALO then
return
end
local v = parsed_data.value
if v == nil then
return
end
local g = v - 10
if g < -10 then g = -10 end
if g > 10 then g = 10 end
MIC_WAKE_CFG.gain = g
MIC_PCM_REC_CFG.gain = g
print("Mic gain=" .. tostring(g) .. " (dev test)")
if listening and not recording then
pcall(frame.microphone.stop)
while frame.microphone.read(200) ~= nil do end
if pcall(frame.microphone.start, MIC_WAKE_CFG) then
enable_firmware_aec()
end
end
end
handlers[CLEAR_TSB_MSG] = function(parsed_data)
if ui:is("EncounterLayout") or ui:is("TextLayout") then
if IS_HALO and ui.body then
frame.display.rect(ui.body.x, ui.body.y, ui.body.w, ui.body.h, 0x000000, true)
end
if ui.body and ui.body.clear_text then
ui.body:clear_text()
elseif ui.body and ui.body.clear_lines then
ui.body:clear_lines()
end
ui:invalidate()
end
state[TSB_MSG] = nil
collectgarbage()
end
handlers[TSB_MSG] = function(parsed_data)
if IS_HALO then
return
end
if parsed_data ~= nil and (ui:is("EncounterLayout") or ui:is("TextLayout")) then
local tsb = parsed_data
if #tsb.sprites > 0 and ui.body and ui.body.set_lines then
ui.body:set_lines(tsb.sprites, tsb.line_height)
ui:invalidate()
end
end
end
handlers[CLEAR_ISB_MSG] = function(parsed_data)
local prev = state[ISB_MSG]
if prev ~= nil and prev.active_sprites ~= nil and prev.total_sprites ~= nil then
if prev.active_sprites < prev.total_sprites then
print("ISB:miss " .. tostring(prev.active_sprites) .. "/" .. tostring(prev.total_sprites))
end
end
if ui:is("EncounterLayout") or ui:is("ImageLayout") then
ui.image:clear_lines()
if ui.bg then
ui.bg.last_active_segments = -1
ui.bg:invalidate()
end
ui:invalidate()
end
state[ISB_MSG] = nil
collectgarbage()
end
handlers[ISB_MSG] = function(parsed_data)
wake_panel_for_content()
if IS_HALO and display_in_power_save then
display_wake(DISPLAY_OWNER_NONE)
end
if parsed_data ~= nil and (ui:is("EncounterLayout") or ui:is("ImageLayout")) then
local isb = parsed_data
if isb.current_sprite_index > 0 and isb.active_sprites == isb.total_sprites then
ui.image:set_lines(isb.sprites, isb.sprite_line_height)
if ui.bg and ui.bg.invalidate then
ui.bg:invalidate()
end
ui:invalidate()
print("ISB:ok")
end
else
print("Warning: Received ISB_MSG but current layout is not EncounterLayout or ImageLayout. Ignoring.")
state[ISB_MSG] = nil
end
end
handlers[STANDBY_MSG] = function(parsed)
print('Standby message received from phone')
local listen_on_wake = parsed ~= nil and parsed.value == 1
enter_standby(listen_on_wake)
end
local hw_faults = {}
if IS_HALO then
local ok, err = pcall(frame.display.power_save, false)
if not ok then
table.insert(hw_faults, "Display")
print("HW_FAULT:Display:" .. tostring(err))
else
display_in_power_save = false
end
pcall(frame.display.brightness, 50)
pcall(frame.display.clear)
configure_button_callbacks('init')
if frame.microphone.aec_tune ~= nil then
apply_aec_tune(AEC_TUNE_DEFAULTS)
end
ok, err = pcall(frame.camera.power_save, false)
if not ok then
table.insert(hw_faults, "Camera")
print("HW_FAULT:Camera:" .. tostring(err))
end
pcall(frame.camera.power_save, true)
else
frame.display.text("\u{F000D}", 100, 100)
frame.display.show()
end
collectgarbage("collect")
if #hw_faults > 0 then
print("App started|FAULTS:" .. table.concat(hw_faults, ","))
else
print("App started")
end
frame.sleep(0.001) -- TODO remove: yield for a moment to allow print to transmit
local last_msg_time = frame.time.utc()
local function mic_packet_bytes()
if listening and not recording then
return lc3_aligned_mtu()
end
return ble_packet_payload() // 2 * 2
end
local function send_ready_mic_packet()
local audio_data = frame.microphone.read(mic_packet_bytes())
if audio_data ~= nil and audio_data ~= '' then
send_data(string.char(AUDIO_DATA_NON_FINAL_MSG) .. audio_data)
end
end
local PHOTO_SEND_SLICE_SEC = 0.03
local function start_capture()
local settings = capture_settings
capture_settings = nil
local ok, err = pcall(function()
if not IS_FRAME then
local pipeline = {}
frame.camera.mpix.op.debayer_2x2(pipeline)
frame.camera.mpix.op.correct_black_level(pipeline)
frame.camera.mpix.op.correct_white_balance(pipeline)
frame.camera.mpix.op.jpeg_encode(pipeline)
frame.camera.mpix.set_pipeline(pipeline)
end
frame.camera.capture{resolution=settings.resolution, quality=settings.quality}
end)
if not ok then
if is_interrupt(err) then
error(err)
end
print('Camera capture failed: ' .. tostring(err))
camera_sleep()
photo_status = 'idle'
return
end
photo_status = 'processing'
photo_capture_started_at = frame.time.utc()
end
while true do
local loop_ok, loop_err = pcall(function()
if pending_post_standby_ui then
pending_post_standby_ui = false
apply_post_standby_ui(not pending_post_standby_disconnected)
last_batt_update = 0
end
local items = data.process_raw_items()
if #charging_hold_deferred_items > 0 then
for i = 1, #items do
charging_hold_deferred_items[#charging_hold_deferred_items + 1] = items[i]
end
items = charging_hold_deferred_items
charging_hold_deferred_items = {}
end
if #items > 0 then
sleep_started = false
disconnected = false
for i = 1, #items do
local flag = items[i][1]
local raw = items[i][2]
if parsers[flag] then
local parsed
if flag == TSB_MSG or flag == ISB_MSG or flag == AVATAR_CACHE_MSG then
parsed = parsers[flag](raw, state[flag])
state[flag] = parsed
else
parsed = parsers[flag](raw)
end
if handlers[flag] then
local ok, err = pcall(handlers[flag], parsed)
if not ok then
if is_interrupt(err) then
error(err, 0)
end
print(err)
end
else
print("Warning: No handler for flag: " .. tostring(flag))
end
else
print("Warning: No parser for flag: " .. tostring(flag))
end
end
last_msg_time = frame.time.utc()
end
if frame.bluetooth.is_connected() == false and not disconnected then
disconnected = true
disconnected_time = frame.time.utc()
pcall(frame.microphone.stop)
while frame.microphone.read(200) ~= nil do end
photo_status = 'idle'
camera_sleep()
listening = false
recording = false
state[TSB_MSG] = nil
state[ISB_MSG] = nil
collectgarbage()
display_wake(DISPLAY_OWNER_NONE)
pcall(frame.display.clear)
ui = PlainTextLayout:new()
ui.header:set_disconnected(false)
ui.body:set_text("disconnected")
ui:invalidate()
elseif disconnected then
if frame.bluetooth.is_connected() then
disconnected = false
state[TSB_MSG] = nil
state[ISB_MSG] = nil
ui = TextLayout:new()
current_layout_code = 1
ui.header:set_disconnected(false)
pcall(frame.display.clear)
ui:invalidate()
elseif (frame.time.utc() - disconnected_time) > 10 then
enter_standby(false)
disconnected = false
if frame.bluetooth.is_connected() then
pcall(frame.display.power_save, false)
state[TSB_MSG] = nil
state[ISB_MSG] = nil
ui = TextLayout:new()
current_layout_code = 1
ui.header:set_disconnected(false)
pcall(frame.display.clear)
ui:invalidate()
end
end
end
if photo_status ~= 'idle' then
if photo_status == 'capturing' then
print("CAPTURE")
local cam_ok, cam_err = pcall(frame.camera.power_save, false)
if not cam_ok then
if is_interrupt(cam_err) then
error(cam_err)
end
print('Camera resume failed: ' .. tostring(cam_err))
photo_status = 'idle'
capture_settings = nil
return
end
if camera_wakes_async() then
photo_status = 'waking'
photo_wake_started_at = frame.time.utc()
else
start_capture()
end
elseif photo_status == 'waking' then
local wake_ok, awake = pcall(frame.camera.is_awake)
if wake_ok and awake then
start_capture()
elseif not wake_ok or (frame.time.utc() - photo_wake_started_at) > PHOTO_WAKE_TIMEOUT_SEC then
if not wake_ok and is_interrupt(awake) then
error(awake)
end
print('Camera wake failed: ' .. tostring(awake))
camera_sleep()
photo_status = 'idle'
capture_settings = nil
end
elseif photo_status == 'processing' then
if frame.camera.image_ready() then
frame.camera.power_save(true)
photo_status = 'sending'
elseif (frame.time.utc() - photo_capture_started_at) > PHOTO_PROCESSING_TIMEOUT_SEC then
print('Photo capture timed out, resetting camera')
pcall(frame.camera.power_save, true)
photo_status = 'idle'
end
elseif photo_status == 'sending' then
local image_bytes = ble_packet_payload()
local slice_end = frame.time.utc() + PHOTO_SEND_SLICE_SEC
repeat
if listening or recording then
send_ready_mic_packet()
end
local image_data = frame.camera.read(image_bytes)
if image_data == nil then
send_data('\x08')
photo_status = 'idle'
break
elseif image_data ~= '' then
send_data('\x07' .. image_data)
end
until frame.time.utc() >= slice_end
end
end
if listening or recording then
local audio_data = nil
local audio_mtu = mic_packet_bytes()
for i = 1, AUDIO_BURST_MAX do
audio_data = frame.microphone.read(audio_mtu)
if audio_data == nil then
send_data(string.char(AUDIO_DATA_FINAL_MSG))
if listening then
print("STOPPED LISTENING (AI)")
listening = false
end
if recording then
print("STOPPED RECORDING (Miniapp)")
recording = false
end
break
elseif audio_data ~= '' then
send_data(string.char(AUDIO_DATA_NON_FINAL_MSG) .. audio_data)
end
end
if photo_status ~= 'sending' then
frame.sleep(DELAY_PER_PACKET)
end
end
ui:update()
if ui.is_dirty then
if IS_HALO and display_in_power_save then
if display_owner ~= DISPLAY_OWNER_TTS_AB and display_owner ~= DISPLAY_OWNER_STANDBY then
display_wake(DISPLAY_OWNER_NONE)
end
end
if not (IS_HALO and display_in_power_save) then
ui:render()
if not IS_HALO then
frame.display.show()
end
end
end
XpCoin.tick(ui, IS_HALO and display_in_power_save)
if listening and photo_status ~= 'sending' then
frame.sleep(0.005)
end
last_batt_update = send_halo_batt_if_elapsed(last_batt_update, BATT_REPORT_INTERVAL_SEC)
maybe_enter_charging_standby()
if not listening and not recording then
if photo_status == 'idle' then
frame.sleep(0.1)
elseif photo_status ~= 'sending' then
frame.sleep(0.005)
end
end
if IS_FRAME then
last_auto_exp = run_auto_exp(last_auto_exp, 0.1)
end
if photo_status == 'sending' then
collectgarbage("step")
else
collectgarbage("collect")
end
end)
if not loop_ok then
if is_interrupt(loop_err) then
print('CTRL+C signal - exiting: ' .. tostring(loop_err))
pcall(frame.microphone.stop)
if IS_HALO then
pcall(frame.speaker.stop)
halo_speaker_started = false
pcall(disarm_aad)
pcall(frame.button.single, nil)
pcall(frame.button.long, nil)
end
pcall(frame.bluetooth.receive_callback, nil)
pcall(frame.display.clear)
pcall(frame.display.show)
break
end
print("LOOP_ERROR:" .. tostring(loop_err))
pcall(function()
local err_text = tostring(loop_err):sub(1, 80)
if IS_HALO then
frame.display.clear()
frame.display.text(err_text, 10, 100, 0xFF0000)
frame.display.show()
else
frame.display.text(err_text, 10, 100)
frame.display.show()
end
end)
frame.sleep(2)  -- Show error for 2 seconds before retrying
pcall(function()
if ui ~= nil then
ui:invalidate()
end
end)
end
end

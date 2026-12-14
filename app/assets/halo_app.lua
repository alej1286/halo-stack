-- halo_local_app.lua
-- App que corre DENTRO de los lentes Halo mientras Halo Local esta conectado.
-- No habla con la nube: solo pasa audio, fotos y botones a tu computadora
-- por Bluetooth y dibuja en la pantalla lo que la computadora le manda.
-- NOTA: este archivo debe ser solo ASCII (sin acentos).

local data = require('data.min')
local code = require('code.min')
local text_page = require('text_page.min')
local camera = require('camera.min')

-- Computadora -> Halo
local CAPTURE_SETTINGS_MSG = 0x0d
local CLEAR_MSG = 0x10
local PAGE_MSG = 0x20
local START_LISTENING_MSG = 0x30
local STOP_LISTENING_MSG = 0x31
local START_PLAYBACK_MSG = 0x40
local STOP_PLAYBACK_MSG = 0x41

-- Halo -> Computadora (coinciden con RxAudio, RxPhoto y RxClick)
local AUDIO_DATA_NON_FINAL_MSG = 0x05
local AUDIO_DATA_FINAL_MSG = 0x06
local CLICK_MSG = 0x0B

local listening = false
local read_size = 240
local page = nil

local function send_click(kind)
	pcall(frame.bluetooth.send, string.char(CLICK_MSG) .. string.char(kind))
end

frame.button.single(function() send_click(1) end)
frame.button.double(function() send_click(2) end)
frame.button.long(function() send_click(3) end)

local function mic_read_size(lc3)
	local mtu = frame.bluetooth.max_length() - 1
	if mtu > 240 then mtu = 240 end
	if lc3 then
		-- tramas LC3 de 40 bytes (32 kbps, 10 ms): leer tramas completas
		return mtu - (mtu % 40)
	end
	return mtu - (mtu % 2)
end

local function start_listening(raw)
	-- payload: [1] codec 0=pcm 1=lc3, [2] ganancia 0..20 (10 = 0 dB),
	--          [3] cancelacion de eco 0/1, [4] modo voz 0/1
	local lc3 = true
	local gain, aec_on, voice = 0, true, true
	if raw ~= nil and #raw >= 4 then
		lc3 = string.byte(raw, 1) ~= 0
		gain = string.byte(raw, 2) - 10
		aec_on = string.byte(raw, 3) ~= 0
		voice = string.byte(raw, 4) ~= 0
	end
	if gain < -10 then gain = -10 elseif gain > 10 then gain = 10 end

	pcall(frame.microphone.stop)
	local ok, err
	if lc3 then
		ok, err = pcall(frame.microphone.start, {encoder='lc3', sample_rate=16000, bitrate=32000, duration=1000, channels=1, gain=gain})
	else
		ok, err = pcall(frame.microphone.start, {encoder='pcm', sample_rate=16000, bit_depth=16, channels=1, gain=gain})
	end
	if not ok then
		print('mic error: ' .. tostring(err))
		pcall(frame.bluetooth.send, string.char(AUDIO_DATA_FINAL_MSG))
		return
	end
	pcall(frame.microphone.aec, aec_on)
	pcall(frame.microphone.voice, voice)
	read_size = mic_read_size(lc3)
	listening = true
end

local function take_photo(raw)
	pcall(frame.camera.power_save, false)
	frame.sleep(0.2)
	local ok, err = pcall(camera.capture_and_send, camera.parse_capture_settings(raw))
	if not ok then
		print('camera error: ' .. tostring(err))
		-- avisar a la computadora que la foto termino (vacia)
		pcall(frame.bluetooth.send, string.char(0x08))
	end
	pcall(frame.camera.power_save, true)
end

local function handle(flag, raw)
	if flag == PAGE_MSG then
		page = text_page.parse_text_page(raw, page)
		if text_page.is_complete(page) then
			frame.display.clear(0)
			text_page.draw(page)
			page = nil
			collectgarbage('collect')
		end
	elseif flag == CLEAR_MSG then
		page = nil
		frame.display.clear(0)
	elseif flag == START_LISTENING_MSG then
		start_listening(raw)
	elseif flag == STOP_LISTENING_MSG then
		pcall(frame.microphone.stop)
	elseif flag == START_PLAYBACK_MSG then
		local vol = code.parse_code(raw).value
		if vol == nil or vol < 1 or vol > 100 then vol = 100 end
		pcall(frame.speaker.start, {encoder='lc3', sample_rate=16000, channels=1, duration=1000, bitrate=32000, volume=vol})
	elseif flag == STOP_PLAYBACK_MSG then
		pcall(frame.speaker.stop)
	elseif flag == CAPTURE_SETTINGS_MSG then
		take_photo(raw)
	end
end

local function pump_microphone()
	for i = 1, 20 do
		local audio = frame.microphone.read(read_size)
		if audio == nil then
			-- microfono detenido: fin del audio
			pcall(frame.bluetooth.send, string.char(AUDIO_DATA_FINAL_MSG))
			listening = false
			return
		elseif audio ~= '' then
			pcall(frame.bluetooth.send, string.char(AUDIO_DATA_NON_FINAL_MSG) .. audio)
		else
			return
		end
	end
end

local function app_loop()
	frame.display.power_save(false)
	frame.display.clear(0)
	pcall(frame.camera.power_save, true)
	-- avisa a la computadora que la app ya arranco
	print('halo_local listo')

	while true do
		local rc, err = pcall(function()
			local items = data.process_raw_items()
			for i = 1, #items do
				handle(items[i][1], items[i][2])
			end

			if listening then
				pump_microphone()
				frame.sleep(0.01)
			else
				frame.sleep(0.05)
			end
		end)

		if rc == false then
			print(err)
			pcall(frame.microphone.stop)
			pcall(frame.speaker.stop)
			frame.display.clear(0)
			break
		end
	end
end

app_loop()

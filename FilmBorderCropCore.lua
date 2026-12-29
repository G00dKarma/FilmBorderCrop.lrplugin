local LrApplication = import "LrApplication"
local LrDialogs = import "LrDialogs"
local LrExportSession = import "LrExportSession"
local LrFileUtils = import "LrFileUtils"
local LrPathUtils = import "LrPathUtils"
local LrPrefs = import "LrPrefs"
local LrProgressScope = import "LrProgressScope"
local LrTasks = import "LrTasks"

local Core = {}

function Core.getDefaultPrefs()
    local prefs = LrPrefs.prefsForPlugin()
    if prefs.borderMode == nil then prefs.borderMode = "fixed" end
    if prefs.borderPct == nil then prefs.borderPct = 1.5 end
    if prefs.straighten == nil then prefs.straighten = true end
    if prefs.maxAngle == nil then prefs.maxAngle = 6.0 end
    if prefs.thresholdOffset == nil then prefs.thresholdOffset = 0 end
    if prefs.angleSource == nil then prefs.angleSource = "best" end
    if prefs.filmFormat == nil then prefs.filmFormat = "auto" end
    if prefs.bwMode == nil then prefs.bwMode = "auto" end
    if prefs.bwContrast == nil then prefs.bwContrast = "natural" end
    if prefs.bwBrightness == nil then prefs.bwBrightness = 0 end
    if prefs.autoRotate == nil then prefs.autoRotate = true end
    if prefs.flipHorizontal == nil then prefs.flipHorizontal = false end
    if prefs.outputMode == nil then prefs.outputMode = "jpeg_positive" end
    if prefs.padBorder == nil then prefs.padBorder = false end
    if prefs.debugMode == nil then prefs.debugMode = false end
    if prefs.pythonPath == nil then prefs.pythonPath = "" end
    return prefs
end

local ENGINE_WIN_URL = "https://github.com/G00dKarma/FilmBorderCrop.lrplugin/releases/latest/download/film_crop_detector-win-x64.zip"
local ENGINE_MAC_URL = "https://github.com/G00dKarma/FilmBorderCrop.lrplugin/releases/latest/download/film_crop_detector-macos.tar.gz"
local MODEL_URL = "https://huggingface.co/DuarteBarbosa/deep-image-orientation-detection/resolve/main/orientation_model_v2_0.9882.onnx"
local MODEL_FILENAME = "orientation_model_v2_0.9882.onnx"
local BORDER_MODEL_URL = "https://github.com/G00dKarma/FilmBorderCrop.lrplugin/releases/latest/download/film_border_v1.onnx"
local BORDER_MODEL_FILENAME = "film_border_v1.onnx"

local function joinPath(base, ...)
    local p = base
    for _, part in ipairs({ ... }) do
        p = LrPathUtils.child(p, part)
    end
    return p
end

local function isDirWritable(dirPath)
    LrFileUtils.createAllDirectories(dirPath)
    local probe = LrPathUtils.child(dirPath, ".fbc_write_test")
    local f = io.open(probe, "w")
    if not f then
        return false
    end
    f:write("ok")
    f:close()
    LrFileUtils.delete(probe)
    return true
end

local function getStorageRoot()
    local pluginBinTest = LrPathUtils.child(_PLUGIN.path, "bin")
    if isDirWritable(pluginBinTest) then
        return _PLUGIN.path
    end
    local appDataRoot = LrPathUtils.child(LrPathUtils.getStandardFilePath("appData"), "FilmBorderCrop")
    LrFileUtils.createAllDirectories(appDataRoot)
    return appDataRoot
end

local function getBinaryRelPath()
    if WIN_ENV then
        return "bin", "win", "film_crop_detector.exe"
    end
    return "bin", "mac", "film_crop_detector"
end

local function findStandaloneBinary()
    local b1, b2, b3 = getBinaryRelPath()
    local pluginBin = joinPath(_PLUGIN.path, b1, b2, b3)
    if LrFileUtils.exists(pluginBin) then
        return pluginBin
    end
    local appDataBin = joinPath(LrPathUtils.getStandardFilePath("appData"), "FilmBorderCrop", b1, b2, b3)
    if LrFileUtils.exists(appDataBin) then
        return appDataBin
    end
    return nil
end

local function findNamedModel(filename)
    local pluginModel = joinPath(_PLUGIN.path, "models", filename)
    if LrFileUtils.exists(pluginModel) then
        return pluginModel
    end
    local appDataModel = joinPath(LrPathUtils.getStandardFilePath("appData"), "FilmBorderCrop", "models", filename)
    if LrFileUtils.exists(appDataModel) then
        return appDataModel
    end
    return nil
end

local function findOrientationModel()
    return findNamedModel(MODEL_FILENAME)
end

local function findBorderModel()
    return findNamedModel(BORDER_MODEL_FILENAME)
end

local function findVenvPython()
    if WIN_ENV then
        local pw = joinPath(_PLUGIN.path, ".venv", "Scripts", "pythonw.exe")
        if LrFileUtils.exists(pw) then return pw end
        local p = joinPath(_PLUGIN.path, ".venv", "Scripts", "python.exe")
        if LrFileUtils.exists(p) then return p end
    else
        local p3 = joinPath(_PLUGIN.path, ".venv", "bin", "python3")
        if LrFileUtils.exists(p3) then return p3 end
    end
    return nil
end

function Core.getInstallStatus()
    local binaryPath = findStandaloneBinary()
    local venvPython = findVenvPython()
    local modelPath = findOrientationModel()
    local borderModelPath = findBorderModel()
    local storageRoot = getStorageRoot()
    return {
        hasBinary = binaryPath ~= nil,
        binaryPath = binaryPath,
        hasVenv = venvPython ~= nil,
        venvPython = venvPython,
        hasModel = modelPath ~= nil,
        modelPath = modelPath,
        hasBorderModel = borderModelPath ~= nil,
        borderModelPath = borderModelPath,
        storageRoot = storageRoot,
    }
end

local function resolveRunner(prefs)
    local binaryPath = findStandaloneBinary()
    if binaryPath then
        return { mode = "binary", exe = binaryPath }
    end

    local scriptPath = LrPathUtils.child(_PLUGIN.path, "film_crop_detector.py")
    if not LrFileUtils.exists(scriptPath) then
        return nil
    end

    if prefs and prefs.pythonPath and prefs.pythonPath ~= "" and LrFileUtils.exists(prefs.pythonPath) then
        return { mode = "python", exe = prefs.pythonPath, script = scriptPath }
    end

    local venvPython = findVenvPython()
    if venvPython then
        return { mode = "python", exe = venvPython, script = scriptPath }
    end

    return nil
end

local function psEscapeSingleQuote(str)
    return string.gsub(tostring(str), "'", "''")
end

local function shEscapeSingleQuote(str)
    return "'" .. string.gsub(tostring(str), "'", "'\\''") .. "'"
end

local function fileSizeBytes(path)
    if not path or not LrFileUtils.exists(path) then
        return 0
    end
    local attrs = LrFileUtils.fileAttributes(path)
    if attrs and attrs.fileSize then
        return tonumber(attrs.fileSize) or 0
    end
    return 0
end

local function readTailText(path, maxChars)
    local f = io.open(path, "r")
    if not f then return "" end
    local content = f:read("*all") or ""
    f:close()
    if #content > maxChars then
        return string.sub(content, #content - maxChars + 1)
    end
    return content
end

function Core.getPendingDownloadBytes()
    local total = 0
    local tempDir = LrPathUtils.getStandardFilePath("temp")
    total = total + fileSizeBytes(LrPathUtils.child(tempDir, "fbc_engine_win.zip"))
    total = total + fileSizeBytes(LrPathUtils.child(tempDir, "fbc_engine_mac.tar.gz"))

    for _, fname in ipairs({ MODEL_FILENAME, BORDER_MODEL_FILENAME }) do
        local pluginTmp = joinPath(_PLUGIN.path, "models", fname .. ".tmp")
        local appTmp = joinPath(LrPathUtils.getStandardFilePath("appData"), "FilmBorderCrop", "models", fname .. ".tmp")
        total = total + math.max(fileSizeBytes(pluginTmp), fileSizeBytes(appTmp))
    end
    return total
end

function Core.installEngine(statusCb, forceDownload)
    if not forceDownload then
        local existing = findStandaloneBinary()
        if existing then
            return true, existing
        end
    end

    local root = getStorageRoot()
    local b1, b2, b3 = getBinaryRelPath()
    local destDir = joinPath(root, b1, b2)
    local destExe = joinPath(destDir, b3)
    LrFileUtils.createAllDirectories(destDir)

    local tempDir = LrPathUtils.getStandardFilePath("temp")
    if statusCb then
        statusCb("Загрузка движка (~44 МБ)")
    end

    if WIN_ENV then
        local zipPath = LrPathUtils.child(tempDir, "fbc_engine_win.zip")
        local stageDir = LrPathUtils.child(tempDir, "fbc_engine_stage")
        local psPath = LrPathUtils.child(tempDir, "fbc_install_engine.ps1")
        local logPath = LrPathUtils.child(tempDir, "fbc_install_engine.log")
        local psBody = table.concat({
            "$ErrorActionPreference = 'Stop'",
            "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12",
            string.format("$url = '%s'", psEscapeSingleQuote(ENGINE_WIN_URL)),
            string.format("$zip = '%s'", psEscapeSingleQuote(zipPath)),
            string.format("$stage = '%s'", psEscapeSingleQuote(stageDir)),
            string.format("$dest = '%s'", psEscapeSingleQuote(destDir)),
            string.format("$exe = '%s'", psEscapeSingleQuote(destExe)),
            string.format("$log = '%s'", psEscapeSingleQuote(logPath)),
            "try {",
            "  if (Test-Path $zip) { Remove-Item -Force $zip }",
            "  if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }",
            "  $curl = Get-Command curl.exe -ErrorAction SilentlyContinue",
            "  if ($curl) {",
            "    & $curl.Source -fL --retry 3 --connect-timeout 20 -sS $url -o $zip 2>$log",
            "    if ($LASTEXITCODE -ne 0) { throw (Get-Content $log -Raw) }",
            "  } else {",
            "    $wc = New-Object System.Net.WebClient",
            "    $wc.DownloadFile($url, $zip)",
            "  }",
            "  Expand-Archive -Path $zip -DestinationPath $stage -Force",
            "  $found = Get-ChildItem -Path $stage -Filter 'film_crop_detector.exe' -Recurse | Select-Object -First 1",
            "  if (-not $found) { throw 'film_crop_detector.exe missing in archive' }",
            "  New-Item -ItemType Directory -Force -Path $dest | Out-Null",
            "  Copy-Item -Path $found.FullName -Destination $exe -Force",
            "  Remove-Item -Force $zip -ErrorAction SilentlyContinue",
            "  Remove-Item -Recurse -Force $stage -ErrorAction SilentlyContinue",
            "} catch {",
            "  $_ | Out-String | Set-Content -Path $log -Encoding UTF8",
            "  exit 1",
            "}",
        }, "\r\n")

        local f = io.open(psPath, "w")
        if not f then
            return false, "Не удалось создать временный скрипт установки"
        end
        f:write(psBody)
        f:close()

        if LrFileUtils.exists(logPath) then LrFileUtils.delete(logPath) end
        local cmd = string.format('""powershell.exe" -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%s""', psPath)
        local code = LrTasks.execute(cmd)
        local errDetail = readTailText(logPath, 500)
        if LrFileUtils.exists(psPath) then LrFileUtils.delete(psPath) end
        if code ~= 0 or not LrFileUtils.exists(destExe) then
            local extra = (errDetail ~= "") and ("\n\nДетали:\n" .. errDetail) or ""
            return false, "Не удалось скачать или распаковать движок (код " .. tostring(code) .. ")." .. extra
        end
        return true, destExe
    else
        local tgzPath = LrPathUtils.child(tempDir, "fbc_engine_mac.tar.gz")
        local cmd = table.concat({
            "curl -fL --retry 3",
            shEscapeSingleQuote(ENGINE_MAC_URL),
            "-o", shEscapeSingleQuote(tgzPath),
            "&& mkdir -p", shEscapeSingleQuote(destDir),
            "&& tar -xzf", shEscapeSingleQuote(tgzPath), "-C", shEscapeSingleQuote(destDir),
            "&& chmod +x", shEscapeSingleQuote(destExe),
            "&& rm -f", shEscapeSingleQuote(tgzPath),
        }, " ")
        local code = LrTasks.execute(cmd)
        if code ~= 0 or not LrFileUtils.exists(destExe) then
            return false, "Не удалось скачать или распаковать движок macOS (код " .. tostring(code) .. ")."
        end
        return true, destExe
    end
end

local function downloadOnnxModel(filename, url, minBytes, label, tag, statusCb, forceDownload)
    if not forceDownload then
        local existing = findNamedModel(filename)
        if existing then
            return true, existing
        end
    end

    local root = getStorageRoot()
    local modelsDir = LrPathUtils.child(root, "models")
    local destModel = LrPathUtils.child(modelsDir, filename)
    local tmpModel = destModel .. ".tmp"
    LrFileUtils.createAllDirectories(modelsDir)

    if statusCb then
        statusCb(label)
    end

    local tempDir = LrPathUtils.getStandardFilePath("temp")
    if WIN_ENV then
        local psPath = LrPathUtils.child(tempDir, "fbc_install_" .. tag .. ".ps1")
        local logPath = LrPathUtils.child(tempDir, "fbc_install_" .. tag .. ".log")
        local psBody = table.concat({
            "$ErrorActionPreference = 'Stop'",
            "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12",
            string.format("$url = '%s'", psEscapeSingleQuote(url)),
            string.format("$tmp = '%s'", psEscapeSingleQuote(tmpModel)),
            string.format("$dest = '%s'", psEscapeSingleQuote(destModel)),
            string.format("$log = '%s'", psEscapeSingleQuote(logPath)),
            "try {",
            "  if (Test-Path $tmp) { Remove-Item -Force $tmp }",
            "  $curl = Get-Command curl.exe -ErrorAction SilentlyContinue",
            "  if ($curl) {",
            "    & $curl.Source -fL --retry 3 --connect-timeout 20 -sS $url -o $tmp 2>$log",
            "    if ($LASTEXITCODE -ne 0) { throw (Get-Content $log -Raw) }",
            "  } else {",
            "    $wc = New-Object System.Net.WebClient",
            "    $wc.DownloadFile($url, $tmp)",
            "  }",
            string.format("  if ((Get-Item $tmp).Length -lt %d) { throw 'Downloaded model looks incomplete' }", minBytes),
            "  Move-Item -Path $tmp -Destination $dest -Force",
            "} catch {",
            "  $_ | Out-String | Set-Content -Path $log -Encoding UTF8",
            "  exit 1",
            "}",
        }, "\r\n")

        local f = io.open(psPath, "w")
        if not f then
            return false, "Не удалось создать временный скрипт загрузки модели"
        end
        f:write(psBody)
        f:close()

        if LrFileUtils.exists(logPath) then LrFileUtils.delete(logPath) end
        local cmd = string.format('""powershell.exe" -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%s""', psPath)
        local code = LrTasks.execute(cmd)
        local errDetail = readTailText(logPath, 500)
        if LrFileUtils.exists(psPath) then LrFileUtils.delete(psPath) end
        if code ~= 0 or not LrFileUtils.exists(destModel) then
            local extra = (errDetail ~= "") and ("\n\nДетали:\n" .. errDetail) or ""
            return false, "Не удалось скачать ИИ-модель (код " .. tostring(code) .. ")." .. extra
        end
        return true, destModel
    else
        local cmd = table.concat({
            "curl -fL --retry 3",
            shEscapeSingleQuote(url),
            "-o", shEscapeSingleQuote(tmpModel),
            "&& mv -f", shEscapeSingleQuote(tmpModel), shEscapeSingleQuote(destModel),
        }, " ")
        local code = LrTasks.execute(cmd)
        if code ~= 0 or not LrFileUtils.exists(destModel) then
            return false, "Не удалось скачать ИИ-модель macOS (код " .. tostring(code) .. ")."
        end
        return true, destModel
    end
end

function Core.installModel(statusCb, forceDownload)
    return downloadOnnxModel(MODEL_FILENAME, MODEL_URL, 10000000, "Загрузка ИИ-модели автоповорота (~80 МБ)", "model", statusCb, forceDownload)
end

function Core.installBorderModel(statusCb, forceDownload)
    return downloadOnnxModel(BORDER_MODEL_FILENAME, BORDER_MODEL_URL, 2000000, "Загрузка ИИ-модели рамки (~8 МБ)", "border_model", statusCb, forceDownload)
end

local function readKvFile(path)
    local f = io.open(path, "r")
    if not f then
        return nil, "Не удалось открыть файл результата: " .. tostring(path)
    end
    local content = f:read("*all")
    f:close()

    local data = {}
    for line in string.gmatch(content or "", "[^\r\n]+") do
        local k, v = string.match(line, "^([^=]+)=(.*)$")
        if k then
            data[k] = v
        end
    end
    return data, nil
end

local function fetchJpegPreview(photo, timeoutSec)
    local done = false
    local jpegBytes = nil
    local errText = nil

    -- Keep reference alive so Lua GC does not cancel the async request
    local req = photo:requestJpegThumbnail(1600, 1600, function(bytes, err)
        if done then
            return
        end
        if bytes then
            jpegBytes = bytes
            done = true
        elseif err then
            errText = tostring(err)
            done = true
        end
    end)

    local elapsed = 0
    while not done and elapsed < timeoutSec do
        LrTasks.sleep(0.05)
        elapsed = elapsed + 0.05
    end

    local _ = req -- prevent unused optimization / early GC
    if not done then
        return nil, "Таймаут ожидания превью из Lightroom"
    end
    return jpegBytes, errText
end

local function isPhotoCurveInverted(dev)
    local tc = dev and dev.ToneCurvePV2012
    if type(tc) == "table" and #tc >= 4 then
        return (tonumber(tc[2]) or 0) > (tonumber(tc[#tc]) or 0)
    end
    return false
end

local function restoreCropIfNeeded(catalog, photo, prevSettings)
    if not prevSettings then
        return
    end
    catalog:withWriteAccessDo("Restore Settings", function()
        photo:applyDevelopSettings(prevSettings)
    end, { timeout = 10 })
end

local function exportTempJpeg(catalog, photo, tempDir)
    local dev = photo:getDevelopSettings() or {}
    local hadCrop = photo:getRawMetadata("isCropped")
    local prevCrop = nil

    if hadCrop then
        prevCrop = {
            CropLeft = dev.CropLeft or 0.0,
            CropTop = dev.CropTop or 0.0,
            CropRight = dev.CropRight or 1.0,
            CropBottom = dev.CropBottom or 1.0,
            CropAngle = dev.CropAngle or 0.0,
            CropConstrainAspectRatio = dev.CropConstrainAspectRatio,
        }
        catalog:withWriteAccessDo("Temp Reset Crop", function()
            photo:applyDevelopSettings({
                CropLeft = 0.0,
                CropTop = 0.0,
                CropRight = 1.0,
                CropBottom = 1.0,
                CropAngle = 0.0,
                CropConstrainAspectRatio = false,
            })
        end, { timeout = 10 })
    end

    local exportSession = LrExportSession({
        photosToExport = { photo },
        exportSettings = {
            LR_exportServiceProvider = "com.adobe.ag.export.file",
            LR_format = "JPEG",
            LR_export_colorSpace = "sRGB",
            LR_jpeg_quality = 0.90,
            LR_size_resizeType = "wh",
            LR_size_maxWidth = 1600,
            LR_size_maxHeight = 1600,
            LR_size_units = "pixels",
            LR_size_doConstrain = true,
            LR_size_doNotEnlarge = true,
            LR_export_destinationType = "specificFolder",
            LR_export_destinationPathPrefix = tempDir,
            LR_export_useSubfolder = false,
            LR_collisionHandling = "overwrite",
            LR_metadata_includeOnlyCopyright = true,
        },
    })

    exportSession:doExportOnCurrentTask()

    local exportedPath = nil
    local errMsg = nil
    for _, rendition in exportSession:renditions() do
        local success, pathOrMessage = rendition:waitForRender()
        if success then
            exportedPath = pathOrMessage
        else
            errMsg = tostring(pathOrMessage)
        end
        break
    end

    return exportedPath, prevCrop, errMsg
end

local function captureOrigDevelopSnapshot(dev)
    dev = dev or {}
    local snap = {
        CropLeft = dev.CropLeft ~= nil and dev.CropLeft or 0.0,
        CropTop = dev.CropTop ~= nil and dev.CropTop or 0.0,
        CropRight = dev.CropRight ~= nil and dev.CropRight or 1.0,
        CropBottom = dev.CropBottom ~= nil and dev.CropBottom or 1.0,
        CropAngle = dev.CropAngle ~= nil and dev.CropAngle or 0.0,
        CropConstrainAspectRatio = dev.CropConstrainAspectRatio == true,
        CropConstrainToWarp = dev.CropConstrainToWarp ~= nil and dev.CropConstrainToWarp or 0,
        ConvertToGrayscale = dev.ConvertToGrayscale == true,
        EnableToneCurve = dev.EnableToneCurve == true,
        ToneCurveName2012 = dev.ToneCurveName2012 or "Linear",
        ToneCurvePV2012 = dev.ToneCurvePV2012 or { 0, 0, 255, 255 },
        ToneCurvePV2012Red = dev.ToneCurvePV2012Red or { 0, 0, 255, 255 },
        ToneCurvePV2012Green = dev.ToneCurvePV2012Green or { 0, 0, 255, 255 },
        ToneCurvePV2012Blue = dev.ToneCurvePV2012Blue or { 0, 0, 255, 255 },
    }
    if dev.ExtendedToneCurvePV2012 ~= nil then
        snap.ExtendedToneCurvePV2012 = dev.ExtendedToneCurvePV2012
        snap.ExtendedToneCurvePV2012Red = dev.ExtendedToneCurvePV2012Red or { 0, 0, 255, 255 }
        snap.ExtendedToneCurvePV2012Green = dev.ExtendedToneCurvePV2012Green or { 0, 0, 255, 255 }
        snap.ExtendedToneCurvePV2012Blue = dev.ExtendedToneCurvePV2012Blue or { 0, 0, 255, 255 }
    end
    return snap
end

local function applyPhotoRotation(catalog, photo, photos, safePerPhotoRotate, cwDeg)
    local deg = ((tonumber(cwDeg) or 0) % 360 + 360) % 360
    if deg == 0 then
        return
    end
    if not safePerPhotoRotate and #photos > 1 then
        catalog:setSelectedPhotos(photo, { photo })
    end
    if deg == 90 and photo.rotateRight then
        photo:rotateRight()
    elseif deg == 180 and photo.rotateRight then
        photo:rotateRight()
        photo:rotateRight()
    elseif deg == 270 and photo.rotateLeft then
        photo:rotateLeft()
    end
end

local function uniqueDestPath(dirPath, baseName, suffix, ext)
    local tag = suffix or "_pos"
    local candidate = LrPathUtils.child(dirPath, baseName .. tag .. "." .. ext)
    if not LrFileUtils.exists(candidate) then
        return candidate
    end
    for n = 2, 999 do
        local alt = LrPathUtils.child(dirPath, string.format("%s%s_%d.%s", baseName, tag, n, ext))
        if not LrFileUtils.exists(alt) then
            return alt
        end
    end
    return LrPathUtils.child(dirPath, string.format("%s%s_%d.%s", baseName, tag, math.floor(os.clock() * 1000), ext))
end

local function buildPostProcessCommand(runner, exportedPath, padInfo, flipHorizontal)
    local execPrefix
    if runner.mode == "binary" then
        execPrefix = string.format('"%s"', runner.exe)
    else
        execPrefix = string.format('"%s" "%s"', runner.exe, runner.script)
    end
    local padApply = (padInfo ~= nil) and 1 or 0
    local flipApply = flipHorizontal and 1 or 0
    local args = string.format(
        '%s "%s" --pad-apply %d --flip-apply %d --pad-left %.6f --pad-top %.6f --pad-right %.6f --pad-bottom %.6f --pad-gray %.2f --pad-noise %.2f --pad-square %d',
        execPrefix,
        exportedPath,
        padApply,
        flipApply,
        padInfo and padInfo.left or 0.0,
        padInfo and padInfo.top or 0.0,
        padInfo and padInfo.right or 0.0,
        padInfo and padInfo.bottom or 0.0,
        padInfo and padInfo.gray or 10.0,
        padInfo and padInfo.noise or 1.8,
        (padInfo and padInfo.square) and 1 or 0
    )
    if WIN_ENV then
        return '"' .. args .. '"'
    end
    return args
end

local function exportAndImportPositiveCopy(catalog, photo, origSnapshot, rotateCw, photos, safePerPhotoRotate, opts, tempDir, idx, runner, padInfo, flipHorizontal, fileSuffix)
    local origPath = photo:getRawMetadata("path")
    if not origPath or origPath == "" then
        return nil, nil, "не удалось определить путь исходного файла"
    end

    local sourceDir = LrPathUtils.parent(origPath)
    local baseName = LrPathUtils.removeExtension(LrPathUtils.leafName(origPath))
    local isTiff = (opts.outputMode == "tiff_positive")
    local ext = isTiff and "tif" or "jpg"

    local stageDir = LrPathUtils.child(tempDir, string.format("lr_fbc_pos_%d_%d", idx, math.floor(os.clock() * 1000)))
    LrFileUtils.createAllDirectories(stageDir)

    local exportSettings = {
        LR_exportServiceProvider = "com.adobe.ag.export.file",
        LR_format = isTiff and "TIFF" or "JPEG",
        LR_export_colorSpace = "sRGB",
        LR_size_doConstrain = false,
        LR_export_destinationType = "specificFolder",
        LR_export_destinationPathPrefix = stageDir,
        LR_export_useSubfolder = false,
        LR_collisionHandling = "overwrite",
        LR_metadata_includeOnlyCopyright = false,
        LR_reimportExportedPhoto = false,
    }
    if isTiff then
        exportSettings.LR_export_bitDepth = 16
        exportSettings.LR_tiff_compressionMethod = "compressionMethod_ZIP"
    else
        exportSettings.LR_jpeg_quality = 1.0
    end

    local exportSession = LrExportSession({
        photosToExport = { photo },
        exportSettings = exportSettings,
    })
    exportSession:doExportOnCurrentTask()

    local exportedPath = nil
    local errMsg = nil
    for _, rendition in exportSession:renditions() do
        local success, pathOrMessage = rendition:waitForRender()
        if success then
            exportedPath = pathOrMessage
        else
            errMsg = tostring(pathOrMessage)
        end
        break
    end

    if not exportedPath or not LrFileUtils.exists(exportedPath) then
        LrFileUtils.delete(stageDir)
        return nil, nil, errMsg or "экспорт позитивной копии не удался"
    end

    local hasPad = padInfo and ((padInfo.left or 0) > 0 or (padInfo.top or 0) > 0 or (padInfo.right or 0) > 0 or (padInfo.bottom or 0) > 0)
    if runner and (hasPad or flipHorizontal) then
        local postCmd = buildPostProcessCommand(runner, exportedPath, hasPad and padInfo or nil, flipHorizontal)
        local postExit = LrTasks.execute(postCmd)
        if postExit ~= 0 then
            LrFileUtils.delete(stageDir)
            return nil, nil, "ошибка постобработки копии (код " .. tostring(postExit) .. ")"
        end
    end

    local destPath = uniqueDestPath(sourceDir, baseName, fileSuffix, ext)
    -- Use copy + delete instead of move so cross-drive moves (C: temp -> D:/E: catalog) never fail on Windows
    local copied = LrFileUtils.copy(exportedPath, destPath)
    if LrFileUtils.exists(exportedPath) then LrFileUtils.delete(exportedPath) end
    if LrFileUtils.exists(stageDir) then LrFileUtils.delete(stageDir) end

    if not copied or not LrFileUtils.exists(destPath) then
        return nil, nil, "не удалось сохранить файл позитива в папку:\n" .. tostring(sourceDir)
    end

    local importedPhoto = nil
    local importRes = catalog:withWriteAccessDo("Import Positive Film Copy", function()
        local okStack, stacked = pcall(function()
            return catalog:addPhoto(destPath, photo, "below")
        end)
        if okStack and stacked then
            importedPhoto = stacked
        else
            importedPhoto = catalog:addPhoto(destPath)
        end

        -- Keep original negative clean/uninverted in catalog when positive copy is created
        if origSnapshot then
            photo:applyDevelopSettings(origSnapshot)
        end
        if (rotateCw or 0) ~= 0 then
            applyPhotoRotation(catalog, photo, photos, safePerPhotoRotate, (360 - rotateCw) % 360)
        end
    end, { timeout = 15 })

    if importRes ~= "executed" or not importedPhoto then
        return nil, destPath, "файл сохранён, но не добавлен в каталог (" .. tostring(importRes) .. ")"
    end

    return importedPhoto, destPath, nil
end

local function appendDebugLog(debugDir, line)
    if not debugDir then return end
    local logPath = LrPathUtils.child(debugDir, "debug.log")
    local f = io.open(logPath, "a")
    if f then
        f:write(os.date("%Y-%m-%d %H:%M:%S") .. " | " .. tostring(line) .. "\n")
        f:close()
    end
end

local function buildCommand(runner, modelPath, borderModelPath, jpgPath, kvPath, ori, isInvertedFlag, debugImgPath, opts)
    local debugFlag = ""
    if debugImgPath and debugImgPath ~= "" then
        debugFlag = string.format(' --debug-out "%s"', debugImgPath)
    end

    local modelFlag = ""
    if modelPath and modelPath ~= "" then
        modelFlag = string.format(' --model-path "%s"', modelPath)
    end

    local borderModelFlag = ""
    if borderModelPath and borderModelPath ~= "" then
        borderModelFlag = string.format(' --border-model-path "%s"', borderModelPath)
    end

    local execPrefix
    if runner.mode == "binary" then
        execPrefix = string.format('"%s"', runner.exe)
    else
        execPrefix = string.format('"%s" "%s"', runner.exe, runner.script)
    end

    local args = string.format(
        '%s "%s" --border-mode "%s" --border-pct %.3f --straighten %d --max-angle %.2f --threshold-offset %.1f --angle-source "%s" --film-format "%s" --bw-mode "%s" --bw-contrast "%s" --bw-brightness %.1f --auto-rotate %d --flip-horizontal %d --pad-border %d --is-inverted %d --orientation "%s" --out-kv "%s"%s%s%s',
        execPrefix,
        jpgPath,
        opts.borderMode,
        tonumber(opts.borderPct) or 1.5,
        opts.straighten and 1 or 0,
        tonumber(opts.maxAngle) or 6.0,
        tonumber(opts.thresholdOffset) or 0.0,
        opts.angleSource or "best",
        opts.filmFormat or "auto",
        opts.bwMode or "auto",
        opts.bwContrast or "natural",
        tonumber(opts.bwBrightness) or 0.0,
        opts.autoRotate and 1 or 0,
        opts.flipHorizontal and 1 or 0,
        opts.padBorder and 1 or 0,
        isInvertedFlag,
        ori,
        kvPath,
        modelFlag,
        borderModelFlag,
        debugFlag
    )

    if WIN_ENV then
        -- cmd.exe /c requires outer double-quotes when multiple quoted paths exist
        return '"' .. args .. '"'
    end
    return args
end

function Core.runOnSelection(opts)
    LrTasks.startAsyncTask(function()
        local catalog = LrApplication.activeCatalog()
        local photos = catalog:getTargetPhotos()
        if not photos or #photos == 0 then
            LrDialogs.message("Film Border Auto-Crop", "Выберите хотя бы одно фото.", "info")
            return
        end

        local progress = LrProgressScope({
            title = "Выравнивание рамки плёнки",
            functionContext = nil,
        })
        progress:setCancelable(true)

        local runner = resolveRunner(opts)
        if not runner then
            progress:setCaption("Первый запуск: загрузка автономного движка (~35 МБ)...")
            local ok, err = Core.installEngine(function(msg)
                progress:setCaption(msg)
            end, false)
            runner = resolveRunner(opts)
            if not ok or not runner then
                progress:done()
                LrDialogs.message(
                    "Film Border Auto-Crop",
                    "Не удалось автоматически установить движок обработки:\n" .. tostring(err or "ошибка загрузки"),
                    "critical"
                )
                return
            end
        end

        local borderModelPath = findBorderModel()
        if not borderModelPath then
            progress:setCaption("Загрузка ИИ-модели поиска рамки (~8 МБ)...")
            local bOk, bRes = Core.installBorderModel(function(msg)
                progress:setCaption(msg)
            end, false)
            if bOk then
                borderModelPath = bRes
            end
        end

        local modelPath = findOrientationModel()
        if opts.autoRotate and not modelPath then
            progress:setCaption("Первый запуск: загрузка ИИ-модели автоповорота (~80 МБ)...")
            local mOk, mRes = Core.installModel(function(msg)
                progress:setCaption(msg)
            end, false)
            if mOk then
                modelPath = mRes
            end
        end

        local tempDir = LrPathUtils.getStandardFilePath("temp")
        local debugDir = nil
        if opts.debugMode then
            debugDir = LrPathUtils.child(tempDir, "FilmBorderCrop_Debug")
            LrFileUtils.createAllDirectories(debugDir)
            appendDebugLog(debugDir, "=== Start batch: " .. tostring(#photos) .. " photos (" .. runner.mode .. ") ===")
        end

        local okCount = 0
        local failCount = 0
        local posCreatedCount = 0
        local createdPhotos = {}
        local lastErr = nil
        local lastSide = nil
        local lastAngle = nil
        local lastFormat = nil
        local lastConverted = false
        local lastCreatedPos = false
        local lastRotateCw = 0

        local ver = LrApplication.versionTable()
        local safePerPhotoRotate = ver and (ver.major > 11 or (ver.major == 11 and ver.minor >= 4))
        local origActivePhoto = catalog:getTargetPhoto()

        for idx, photo in ipairs(photos) do
            if progress:isCanceled() then
                break
            end

            local name = photo:getFormattedMetadata("fileName") or ("Фото #" .. idx)
            progress:setPortionComplete(idx - 1, #photos)
            progress:setCaption(string.format("%d / %d: %s", idx, #photos, name))

            local stamp = tostring(idx) .. "_" .. tostring(math.floor(os.clock() * 1000))
            local jpgPath = nil
            local prevCropToRestore = nil
            local prepErr = nil

            local devBefore = photo:getDevelopSettings() or {}
            local origSnapshot = captureOrigDevelopSnapshot(devBefore)
            local alreadyInverted = isPhotoCurveInverted(devBefore)
            local prevToRestore = nil
            local isInvertedFlag = alreadyInverted and 1 or 0

            if (opts.bwMode == "force_invert") and alreadyInverted then
                -- Temporarily reset inverted curve so we analyze raw negative tones
                prevToRestore = {
                    ToneCurvePV2012 = devBefore.ToneCurvePV2012,
                    ToneCurveName2012 = devBefore.ToneCurveName2012,
                    ConvertToGrayscale = devBefore.ConvertToGrayscale,
                }
                catalog:withWriteAccessDo("Temp Reset Curve", function()
                    photo:applyDevelopSettings({
                        ToneCurveName2012 = "Linear",
                        ToneCurvePV2012 = { 0, 0, 255, 255 },
                    })
                end, { timeout = 10 })
                isInvertedFlag = 0
            end

            local jpegBytes, previewErr = fetchJpegPreview(photo, 10.0)
            if jpegBytes and not prevToRestore then
                local tmpJpg = LrPathUtils.child(tempDir, "lr_fbc_" .. stamp .. ".jpg")
                local f = io.open(tmpJpg, "wb")
                if f then
                    f:write(jpegBytes)
                    f:close()
                    jpgPath = tmpJpg
                else
                    prepErr = "не удалось записать временный файл"
                end
            else
                -- Fallback when Lightroom cannot supply cached preview (e.g. "error loading thumb")
                -- or when force_invert needs a fresh uninverted render
                local exportedPath, prevCrop, exportErr = exportTempJpeg(catalog, photo, tempDir)
                jpgPath = exportedPath
                if prevCrop then
                    prevCropToRestore = prevCrop
                    if prevToRestore then
                        for k, v in pairs(prevToRestore) do
                            prevCropToRestore[k] = v
                        end
                    end
                elseif prevToRestore then
                    prevCropToRestore = prevToRestore
                end
                prepErr = exportErr or previewErr
            end

            if not jpgPath then
                restoreCropIfNeeded(catalog, photo, prevCropToRestore)
                failCount = failCount + 1
                lastErr = name .. ": " .. tostring(prepErr or "не удалось получить превью")
            else
                local kvPath = LrPathUtils.child(tempDir, "lr_fbc_" .. stamp .. ".txt")
                local debugImgPath = nil
                if debugDir then
                    local safeName = string.gsub(name, "[^%w%._%-]", "_")
                    debugImgPath = LrPathUtils.child(debugDir, safeName .. "_debug.jpg")
                end
                local dev = photo:getDevelopSettings() or {}
                local ori = dev.orientation or "AB"

                local cmd = buildCommand(runner, modelPath, borderModelPath, jpgPath, kvPath, ori, isInvertedFlag, debugImgPath, opts)
                local exitCode = LrTasks.execute(cmd)

                local kv, kvErr = readKvFile(kvPath)
                if debugDir then
                    appendDebugLog(debugDir, string.format(
                        "file=%s ori=%s inv=%d exit=%s ok=%s fmt=%s side=%s angle=%s border=%s rot=%s err=%s",
                        name, ori, isInvertedFlag, tostring(exitCode),
                        tostring(kv and kv.ok), tostring(kv and kv.applied_format),
                        tostring(kv and kv.angle_side), tostring(kv and kv.CropAngle),
                        tostring(kv and kv.border_px), tostring(kv and kv.rotate_cw),
                        tostring((kv and kv.error) or kvErr)
                    ))
                end
                if LrFileUtils.exists(jpgPath) then LrFileUtils.delete(jpgPath) end
                if LrFileUtils.exists(kvPath) then LrFileUtils.delete(kvPath) end

                if exitCode == 0 and kv and kv.ok == "1" then
                    local applyCropBox = (kv.apply_crop_box ~= "0")
                    local cropLeft = tonumber(kv.CropLeft)
                    local cropTop = tonumber(kv.CropTop)
                    local cropRight = tonumber(kv.CropRight)
                    local cropBottom = tonumber(kv.CropBottom)
                    local cropAngle = tonumber(kv.CropAngle) or 0.0

                    local validCrop = (not applyCropBox) or (
                        cropLeft and cropTop and cropRight and cropBottom
                        and cropRight > cropLeft and cropBottom > cropTop
                    )

                    if validCrop then
                        local settingsToApply = {}
                        if applyCropBox then
                            settingsToApply.CropLeft = cropLeft
                            settingsToApply.CropTop = cropTop
                            settingsToApply.CropRight = cropRight
                            settingsToApply.CropBottom = cropBottom
                            settingsToApply.CropAngle = cropAngle
                            settingsToApply.CropConstrainAspectRatio = false
                            settingsToApply.CropConstrainToWarp = 0
                        elseif opts.straighten and math.abs(cropAngle) > 0.02 then
                            settingsToApply.CropAngle = cropAngle
                        end

                        local convertedNow = false
                        if kv.ToneCurvePV2012 and kv.ToneCurvePV2012 ~= "" then
                            local curve = {}
                            for numStr in string.gmatch(kv.ToneCurvePV2012, "[^,]+") do
                                local n = tonumber(numStr)
                                if n then
                                    table.insert(curve, n)
                                end
                            end
                            if #curve >= 4 then
                                settingsToApply.ConvertToGrayscale = true
                                settingsToApply.EnableToneCurve = true
                                settingsToApply.ToneCurveName2012 = "Custom"
                                settingsToApply.ToneCurvePV2012 = curve
                                settingsToApply.ToneCurvePV2012Red = { 0, 0, 255, 255 }
                                settingsToApply.ToneCurvePV2012Green = { 0, 0, 255, 255 }
                                settingsToApply.ToneCurvePV2012Blue = { 0, 0, 255, 255 }
                                if devBefore.ExtendedToneCurvePV2012 ~= nil then
                                    settingsToApply.ExtendedToneCurvePV2012 = curve
                                    settingsToApply.ExtendedToneCurvePV2012Red = { 0, 0, 255, 255 }
                                    settingsToApply.ExtendedToneCurvePV2012Green = { 0, 0, 255, 255 }
                                    settingsToApply.ExtendedToneCurvePV2012Blue = { 0, 0, 255, 255 }
                                end
                                convertedNow = true
                            end
                        end

                        local rotateCw = tonumber(kv.rotate_cw) or 0
                        local hasDevelopEdits = (next(settingsToApply) ~= nil)
                        local historyLabel = convertedNow and "B&W Film Convert & Auto-Crop"
                            or (applyCropBox and "Auto Film Border Crop" or "Auto Straighten & Rotate")
                        local writeRes = "executed"
                        if hasDevelopEdits or rotateCw ~= 0 then
                            writeRes = catalog:withWriteAccessDo(historyLabel, function()
                                if hasDevelopEdits then
                                    photo:applyDevelopSettings(settingsToApply, historyLabel)
                                end
                                applyPhotoRotation(catalog, photo, photos, safePerPhotoRotate, rotateCw)
                            end, { timeout = 10 })
                        end

                        if writeRes == "executed" then
                            local padL = tonumber(kv.pad_left_frac) or 0.0
                            local padT = tonumber(kv.pad_top_frac) or 0.0
                            local padR = tonumber(kv.pad_right_frac) or 0.0
                            local padB = tonumber(kv.pad_bottom_frac) or 0.0
                            local needsPad = opts.padBorder and (padL > 0 or padT > 0 or padR > 0 or padB > 0)
                            local needsFlip = (opts.flipHorizontal == true)

                            local makePositiveCopy = (
                                (convertedNow or alreadyInverted)
                                and (opts.outputMode == "jpeg_positive" or opts.outputMode == "tiff_positive")
                            ) or needsPad or needsFlip

                            if makePositiveCopy then
                                local padInfo = nil
                                if needsPad then
                                    padInfo = {
                                        left = padL,
                                        top = padT,
                                        right = padR,
                                        bottom = padB,
                                        gray = tonumber(kv.pad_gray) or 10.0,
                                        noise = tonumber(kv.pad_noise) or 1.8,
                                        square = (kv.applied_format == "120"),
                                    }
                                end
                                local fileSuffix = (convertedNow or alreadyInverted) and "_pos" or "_flip"
                                local opDesc = needsFlip and (needsPad and " + зеркало + рамка" or " + зеркало") or (needsPad and " + рамка" or " позитива")
                                progress:setCaption(string.format("%d / %d: экспорт%s (%s)...", idx, #photos, opDesc, name))
                                local newPhoto, _, posErr = exportAndImportPositiveCopy(
                                    catalog, photo, origSnapshot, rotateCw, photos, safePerPhotoRotate, opts, tempDir, idx, runner, padInfo, needsFlip, fileSuffix
                                )
                                if newPhoto then
                                    table.insert(createdPhotos, newPhoto)
                                    posCreatedCount = posCreatedCount + 1
                                    okCount = okCount + 1
                                    lastSide = kv.angle_side
                                    lastAngle = cropAngle
                                    lastFormat = kv.applied_format
                                    lastConverted = convertedNow
                                    lastCreatedPos = true
                                    lastRotateCw = rotateCw
                                else
                                    failCount = failCount + 1
                                    lastErr = name .. ": " .. tostring(posErr or "ошибка создания позитива")
                                end
                            else
                                okCount = okCount + 1
                                lastSide = kv.angle_side
                                lastAngle = cropAngle
                                lastFormat = kv.applied_format
                                lastConverted = convertedNow
                                lastCreatedPos = false
                                lastRotateCw = rotateCw
                            end
                        else
                            restoreCropIfNeeded(catalog, photo, prevCropToRestore)
                            failCount = failCount + 1
                            lastErr = name .. ": каталог занят (" .. tostring(writeRes) .. ")"
                        end
                    else
                        restoreCropIfNeeded(catalog, photo, prevCropToRestore)
                        failCount = failCount + 1
                        lastErr = name .. ": некорректные координаты кропа"
                    end
                else
                    restoreCropIfNeeded(catalog, photo, prevCropToRestore)
                    failCount = failCount + 1
                    local msg = (kv and kv.error) or kvErr or ("код ошибки " .. tostring(exitCode))
                    lastErr = name .. ": " .. tostring(msg)
                end
            end

            progress:setPortionComplete(idx, #photos)
            if idx < #photos then
                LrTasks.sleep(0.05)
            end
        end

        progress:done()

        if #createdPhotos > 0 then
            catalog:setSelectedPhotos(createdPhotos[1], createdPhotos)
        elseif not safePerPhotoRotate and #photos > 1 and origActivePhoto then
            catalog:setSelectedPhotos(origActivePhoto, photos)
        end

        if debugDir then
            appendDebugLog(debugDir, string.format("=== Done: ok=%d pos=%d fail=%d ===", okCount, posCreatedCount, failCount))
        end

        if failCount > 0 then
            local extra = debugDir and ("\n\nОтладка сохранена в:\n" .. debugDir) or ""
            LrDialogs.message(
                "Film Border Auto-Crop",
                string.format("Обработано: %d\nОшибок: %d\n\nПоследняя ошибка:\n%s%s", okCount, failCount, tostring(lastErr), extra),
                "warning"
            )
        elseif debugDir then
            LrDialogs.message(
                "Film Border Auto-Crop",
                string.format("Готово! Обработано фото: %d (создано позитивов: %d)\n\nФайлы отладки и debug.log сохранены в:\n%s", okCount, posCreatedCount, debugDir),
                "info"
            )
        elseif okCount > 1 then
            local msg = (posCreatedCount > 0)
                and string.format("Создано позитивов: %d (всего обработано: %d)", posCreatedCount, okCount)
                or string.format("Рамка выровнена: %d фото", okCount)
            LrDialogs.showBezel(msg, 2.8)
        elseif okCount == 1 then
            local sideNames = { top = "верх", bottom = "низ", left = "лево", right = "право" }
            local sideLabel = sideNames[lastSide] or tostring(lastSide or "авто")
            local fmtLabel = (lastFormat == "120") and "120 (1:1)" or "35мм"
            local actionLabel
            if lastCreatedPos then
                if not lastConverted and opts.flipHorizontal then
                    actionLabel = (opts.outputMode == "tiff_positive") and "Зеркальный TIFF 16-bit" or "Зеркальный JPEG"
                else
                    actionLabel = (opts.outputMode == "tiff_positive") and "Позитив TIFF 16-bit" or "Позитив JPEG"
                end
            elseif opts.borderMode == "no_crop" then
                actionLabel = "Выравнивание и поворот"
            elseif opts.borderMode == "crop_out" then
                actionLabel = "Обрезано без рамки"
            elseif lastConverted then
                actionLabel = "Ч/Б инверсия + рамка"
            else
                actionLabel = "Рамка выровнена"
            end
            local rotLabel = (lastRotateCw ~= 0) and string.format(", поворот +%d°", lastRotateCw) or ""
            local flipLabel = (lastCreatedPos and opts.flipHorizontal and lastConverted) and ", зеркало" or ""
            LrDialogs.showBezel(string.format("%s (%s, %s, %.2f°%s%s)", actionLabel, fmtLabel, sideLabel, lastAngle or 0.0, rotLabel, flipLabel), 2.8)
        end
    end)
end

return Core

local LrBinding = import "LrBinding"
local LrColor = import "LrColor"
local LrDialogs = import "LrDialogs"
local LrProgressScope = import "LrProgressScope"
local LrTasks = import "LrTasks"
local LrView = import "LrView"

local Core = require "FilmBorderCropCore"

local autoInstallAttempted = false

local function refreshStatus(propertyTable)
    local st = Core.getInstallStatus()
    if st.hasBinary then
        propertyTable.engineStatus = "✓ Установлен автономный движок (" .. st.binaryPath .. ")"
    elseif st.hasVenv then
        propertyTable.engineStatus = "✓ Локальное окружение Python (.venv): " .. st.venvPython
    else
        propertyTable.engineStatus = "⚠ Движок не установлен — скачается автоматически (~44 МБ)"
    end

    if st.hasModel then
        propertyTable.modelStatus = "✓ Установлена ИИ-модель автоповорота (" .. st.modelPath .. ")"
    else
        propertyTable.modelStatus = "○ ИИ-модель автоповорота не скачана (~80 МБ)"
    end

    if st.hasBorderModel then
        propertyTable.borderModelStatus = "✓ Установлена ИИ-модель рамки (" .. st.borderModelPath .. ")"
    else
        propertyTable.borderModelStatus = "○ ИИ-модель рамки скачается автоматически (~8 МБ)"
    end

    propertyTable.storageRoot = st.storageRoot or _PLUGIN.path
end

local function runInstallTask(propertyTable, includeEngine, includeModel, forceDownload, showPopup)
    if propertyTable.isBusy then
        if showPopup then
            LrDialogs.message("Film Border & B&W Lab", "Установка уже выполняется, подождите...", "info")
        end
        return
    end

    propertyTable.isBusy = true
    propertyTable.actionLog = "⏳ Подготовка загрузки..."

    LrTasks.startAsyncTask(function()
        local progress = LrProgressScope({
            title = "Film Border & B&W Lab — Установка компонентов",
        })
        progress:setIndeterminate()

        local watchActive = true
        local stageLabel = "Подключение к серверу..."
        local t0 = os.clock()
        LrTasks.startAsyncTask(function()
            while watchActive do
                local bytes = Core.getPendingDownloadBytes()
                local elapsed = math.floor(os.clock() - t0)
                local msg
                if bytes > 0 then
                    msg = string.format("⏳ %s — скачано %.1f МБ (%d сек)...", stageLabel, bytes / (1024.0 * 1024.0), elapsed)
                else
                    msg = string.format("⏳ %s (%d сек)...", stageLabel, elapsed)
                end
                propertyTable.actionLog = msg
                progress:setCaption(msg)
                LrTasks.sleep(0.4)
            end
        end)

        local ok = true
        local err = nil
        local enginePath = nil
        local borderModelPath = nil
        local modelPath = nil

        if includeEngine then
            stageLabel = "Скачивание движка (~44 МБ)"
            local eOk, eRes = Core.installEngine(function(msg)
                stageLabel = msg
            end, forceDownload)
            if eOk then
                enginePath = eRes
            else
                ok = false
                err = eRes
            end
            if ok then
                stageLabel = "Скачивание ИИ-модели рамки (~8 МБ)"
                local bOk, bRes = Core.installBorderModel(function(msg)
                    stageLabel = msg
                end, false)
                if bOk then
                    borderModelPath = bRes
                end
            end
        end

        if ok and includeModel then
            stageLabel = "Скачивание ИИ-модели автоповорота (~80 МБ)"
            local mOk, mRes = Core.installModel(function(msg)
                stageLabel = msg
            end, forceDownload)
            if mOk then
                modelPath = mRes
            else
                ok = false
                err = mRes
            end
        end

        watchActive = false
        LrTasks.sleep(0.05)
        progress:done()
        refreshStatus(propertyTable)

        if ok then
            propertyTable.actionLog = "✓ Готово! Компоненты установлены и готовы к работе."
            if showPopup then
                local lines = { "Установка успешно завершена! Python устанавливать не нужно." }
                if enginePath then table.insert(lines, "\nДвижок:\n" .. tostring(enginePath)) end
                if borderModelPath then table.insert(lines, "\nИИ-модель рамки:\n" .. tostring(borderModelPath)) end
                if modelPath then table.insert(lines, "\nИИ-модель автоповорота:\n" .. tostring(modelPath)) end
                LrDialogs.message("Film Border & B&W Lab", table.concat(lines, "\n"), "info")
            end
        else
            propertyTable.actionLog = "✗ Ошибка: " .. tostring(err or "неизвестная ошибка")
            if showPopup then
                LrDialogs.message("Film Border & B&W Lab — Ошибка установки", tostring(err or "Неизвестная ошибка"), "warning")
            end
        end

        propertyTable.isBusy = false
    end)
end

return {
    startDialog = function(propertyTable)
        propertyTable.isBusy = false
        propertyTable.actionLog = "Готов к проверке или загрузке компонентов."
        refreshStatus(propertyTable)

        local st = Core.getInstallStatus()
        if not st.hasBinary and not st.hasVenv and not autoInstallAttempted then
            autoInstallAttempted = true
            runInstallTask(propertyTable, true, false, false, false)
        end
    end,

    sectionsForTopOfDialog = function(f, propertyTable)
        local bind = LrView.bind
        return {
            {
                title = "Film Border & B&W Lab — Автономный движок и ИИ-модель",
                bind_to_object = propertyTable,
                synopsis = bind "engineStatus",

                f:row {
                    f:static_text {
                        title = "Движок обработки:",
                        width = 140,
                        alignment = "right",
                    },
                    f:static_text {
                        title = bind "engineStatus",
                        width_in_chars = 58,
                    },
                },

                f:row {
                    f:static_text {
                        title = "ИИ-модель (верх):",
                        width = 140,
                        alignment = "right",
                    },
                    f:static_text {
                        title = bind "modelStatus",
                        width_in_chars = 58,
                    },
                },

                f:row {
                    f:static_text {
                        title = "ИИ-модель (рамка):",
                        width = 140,
                        alignment = "right",
                    },
                    f:static_text {
                        title = bind "borderModelStatus",
                        width_in_chars = 58,
                    },
                },

                f:row {
                    f:static_text {
                        title = "Папка данных:",
                        width = 140,
                        alignment = "right",
                    },
                    f:static_text {
                        title = bind "storageRoot",
                        width_in_chars = 58,
                        text_color = LrColor(0.45, 0.45, 0.45),
                    },
                },

                f:row {
                    f:static_text {
                        title = "",
                        width = 140,
                    },
                    f:static_text {
                        title = "Python ставить не нужно — автономный движок уже включает всё необходимое.",
                        width_in_chars = 58,
                        text_color = LrColor(0.45, 0.45, 0.45),
                    },
                },

                f:row {
                    f:static_text {
                        title = "",
                        width = 140,
                    },
                    f:push_button {
                        title = "Скачать / Обновить движок (~44 МБ)",
                        enabled = LrBinding.negativeOfKey("isBusy"),
                        action = function()
                            runInstallTask(propertyTable, true, false, true, true)
                        end,
                    },
                    f:push_button {
                        title = "Скачать ИИ-модель (~80 МБ)",
                        enabled = LrBinding.negativeOfKey("isBusy"),
                        action = function()
                            runInstallTask(propertyTable, false, true, true, true)
                        end,
                    },
                    f:push_button {
                        title = "Обновить статус",
                        enabled = LrBinding.negativeOfKey("isBusy"),
                        action = function()
                            refreshStatus(propertyTable)
                            local st = Core.getInstallStatus()
                            propertyTable.actionLog = "Статус обновлён."
                            LrDialogs.message(
                                "Film Border & B&W Lab — Статус",
                                string.format("Движок: %s\n\nИИ-модель рамки: %s\n\nИИ-модель автоповорота: %s",
                                    st.hasBinary and st.binaryPath or (st.hasVenv and (".venv: " .. st.venvPython) or "не установлен"),
                                    st.hasBorderModel and st.borderModelPath or "не скачана",
                                    st.hasModel and st.modelPath or "не скачана"
                                ),
                                "info"
                            )
                        end,
                    },
                },

                f:row {
                    f:static_text {
                        title = "Ход загрузки:",
                        width = 140,
                        alignment = "right",
                    },
                    f:static_text {
                        title = bind "actionLog",
                        width_in_chars = 58,
                        height_in_lines = 2,
                    },
                },
            },
        }
    end,
}

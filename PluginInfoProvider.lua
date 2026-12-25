local LrBinding = import "LrBinding"
local LrColor = import "LrColor"
local LrTasks = import "LrTasks"
local LrView = import "LrView"

local Core = require "FilmBorderCropCore"

local autoInstallAttempted = false

local function refreshStatus(propertyTable)
    local st = Core.getInstallStatus()
    if st.hasBinary then
        propertyTable.engineStatus = "✓ Установлен автономный движок (" .. st.binaryPath .. ")"
    elseif st.hasVenv then
        propertyTable.engineStatus = "✓ Найдено локальное окружение Python (.venv): " .. st.venvPython
    else
        propertyTable.engineStatus = "⚠ Движок не установлен — скачается автоматически (~35 МБ)"
    end

    if st.hasModel then
        propertyTable.modelStatus = "✓ Установлена ИИ-модель автоповорота (" .. st.modelPath .. ")"
    else
        propertyTable.modelStatus = "○ Не скачана (скачается автоматически ~80 МБ при включённом автоповороте)"
    end

    propertyTable.storageRoot = st.storageRoot or _PLUGIN.path
end

local function runInstallTask(propertyTable, includeModel, forceDownload)
    if propertyTable.isBusy then
        return
    end
    propertyTable.isBusy = true
    propertyTable.actionLog = includeModel
        and "Загрузка движка и ИИ-модели, подождите..."
        or "Загрузка автономного движка, подождите..."

    LrTasks.startAsyncTask(function()
        local ok, err = Core.installEngine(function(msg)
            propertyTable.actionLog = msg
        end, forceDownload)

        if ok and includeModel then
            local mOk, mErr = Core.installModel(function(msg)
                propertyTable.actionLog = msg
            end, forceDownload)
            if not mOk then
                ok = false
                err = mErr
            end
        end

        refreshStatus(propertyTable)
        if ok then
            propertyTable.actionLog = "✓ Установка успешно завершена. Python не требуется."
        else
            propertyTable.actionLog = "Ошибка установки: " .. tostring(err or "неизвестная ошибка")
        end
        propertyTable.isBusy = false
    end)
end

return {
    startDialog = function(propertyTable)
        propertyTable.isBusy = false
        propertyTable.actionLog = ""
        refreshStatus(propertyTable)

        local st = Core.getInstallStatus()
        if not st.hasBinary and not st.hasVenv and not autoInstallAttempted then
            autoInstallAttempted = true
            runInstallTask(propertyTable, false, false)
        end
    end,

    sectionsForTopOfDialog = function(f, propertyTable)
        local bind = LrView.bind
        return {
            {
                title = "Film Border & B&W Lab — Автономный движок",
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
                        title = "Модель автоповорота:",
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
                    f:push_button {
                        title = "Установить / Обновить движок",
                        enabled = LrBinding.negativeOfKey("isBusy"),
                        action = function()
                            runInstallTask(propertyTable, false, true)
                        end,
                    },
                    f:push_button {
                        title = "Скачать движок + ИИ-модель (80 МБ)",
                        enabled = LrBinding.negativeOfKey("isBusy"),
                        action = function()
                            runInstallTask(propertyTable, true, true)
                        end,
                    },
                },

                f:row {
                    f:static_text {
                        title = "Статус:",
                        width = 140,
                        alignment = "right",
                    },
                    f:static_text {
                        title = bind "actionLog",
                        width_in_chars = 58,
                    },
                },
            },
        }
    end,
}

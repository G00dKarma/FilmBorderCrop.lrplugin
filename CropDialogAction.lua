local LrBinding = import "LrBinding"
local LrDialogs = import "LrDialogs"
local LrFunctionContext = import "LrFunctionContext"
local LrView = import "LrView"

local Core = require "FilmBorderCropCore"

LrFunctionContext.callWithContext("FilmBorderCropDialog", function(context)
    local prefs = Core.getDefaultPrefs()
    local props = LrBinding.makePropertyTable(context)

    props.borderMode = prefs.borderMode
    props.borderPct = prefs.borderPct
    props.straighten = prefs.straighten
    props.maxAngle = prefs.maxAngle
    props.thresholdOffset = prefs.thresholdOffset
    props.angleSource = prefs.angleSource
    props.filmFormat = prefs.filmFormat
    props.bwMode = prefs.bwMode
    props.bwContrast = prefs.bwContrast
    props.bwBrightness = prefs.bwBrightness
    props.autoRotate = prefs.autoRotate
    props.flipHorizontal = prefs.flipHorizontal
    props.outputMode = prefs.outputMode
    props.padBorder = prefs.padBorder
    props.debugMode = prefs.debugMode
    props.pythonPath = prefs.pythonPath

    local f = LrView.osFactory()
    local bind = LrView.bind

    local contents = f:column {
        bind_to_object = props,
        spacing = f:control_spacing(),
        fill_horizontal = 1,

        f:row {
            f:static_text {
                title = "Результат для негативов:",
                width = 170,
                alignment = "right",
            },
            f:popup_menu {
                value = bind "outputMode",
                items = {
                    { title = "Создать позитив JPEG 100% (ползунки работают нормально)", value = "jpeg_positive" },
                    { title = "Создать позитив TIFF 16-bit (макс. запас для обработки)", value = "tiff_positive" },
                    { title = "Только кривая в Develop (без копии файла, инверсные ползунки)", value = "develop_only" },
                },
                width = 270,
                enabled = bind {
                    keys = {
                        { key = "bwMode" },
                        { key = "flipHorizontal" },
                    },
                    operation = function(binder, value, toView)
                        return props.bwMode ~= "crop_only" or props.flipHorizontal == true
                    end,
                },
            },
        },

        f:row {
            f:static_text {
                title = "Обработка Ч/Б негатива:",
                width = 170,
                alignment = "right",
            },
            f:popup_menu {
                value = bind "bwMode",
                items = {
                    { title = "Авто (инвертировать Ч/Б негатив + рамка)", value = "auto" },
                    { title = "Только рамка (фото уже позитив)", value = "crop_only" },
                    { title = "Инвертировать Ч/Б заново + рамка", value = "force_invert" },
                },
                width = 270,
            },
        },

        f:row {
            f:static_text {
                title = "Ч/Б контраст:",
                width = 170,
                alignment = "right",
            },
            f:popup_menu {
                value = bind "bwContrast",
                items = {
                    { title = "Мягкий (Soft)", value = "soft" },
                    { title = "Натуральный (Natural)", value = "natural" },
                    { title = "Контрастный (Punchy)", value = "punchy" },
                },
                width = 250,
                enabled = bind {
                    key = "bwMode",
                    transform = function(v) return v ~= "crop_only" end,
                },
            },
        },

        f:row {
            f:static_text {
                title = "Яркость позитива:",
                width = 170,
                alignment = "right",
            },
            f:slider {
                value = bind "bwBrightness",
                min = -30,
                max = 30,
                width = 170,
                enabled = bind {
                    key = "bwMode",
                    transform = function(v) return v ~= "crop_only" end,
                },
            },
            f:edit_field {
                value = bind "bwBrightness",
                min = -30,
                max = 30,
                precision = 0,
                width_in_digits = 4,
                enabled = bind {
                    key = "bwMode",
                    transform = function(v) return v ~= "crop_only" end,
                },
            },
        },

        f:row {
            f:static_text {
                title = "Отладка:",
                width = 170,
                alignment = "right",
            },
            f:checkbox {
                title = "Сохранять лог и превью разметки в %TEMP%\\FilmBorderCrop_Debug",
                value = bind "debugMode",
            },
        },

        f:separator { fill_horizontal = 1 },

        f:row {
            f:static_text {
                title = "Формат негатива:",
                width = 170,
                alignment = "right",
            },
            f:popup_menu {
                value = bind "filmFormat",
                items = {
                    { title = "Авто (тип 35 / тип 120 → 1:1)", value = "auto" },
                    { title = "Тип 35 (пропорции 3:2)", value = "35mm" },
                    { title = "Тип 120 (всегда 1:1)", value = "120" },
                },
                width = 270,
                enabled = bind {
                    key = "borderMode",
                    transform = function(v) return v ~= "no_crop" end,
                },
            },
        },

        f:row {
            f:static_text {
                title = "Рамка / Кадрирование:",
                width = 170,
                alignment = "right",
            },
            f:popup_menu {
                value = bind "borderMode",
                items = {
                    { title = "Оставлять ровную рамку (% от кадра)", value = "fixed" },
                    { title = "Оставлять рамку по самому узкому краю", value = "match_min" },
                    { title = "Убрать рамку (обрезать чёрные поля)", value = "crop_out" },
                    { title = "Не кадрировать (только наклон и поворот)", value = "no_crop" },
                },
                width = 270,
            },
        },

        f:row {
            f:static_text {
                title = "Ширина рамки (%):",
                width = 170,
                alignment = "right",
            },
            f:slider {
                value = bind "borderPct",
                min = 0.2,
                max = 6.0,
                width = 170,
                enabled = bind {
                    key = "borderMode",
                    transform = function(v) return v == "fixed" end,
                },
            },
            f:edit_field {
                value = bind "borderPct",
                min = 0.0,
                max = 10.0,
                precision = 2,
                width_in_digits = 5,
                enabled = bind {
                    key = "borderMode",
                    transform = function(v) return v == "fixed" end,
                },
            },
        },

        f:row {
            f:static_text {
                title = "Недостающая рамка:",
                width = 170,
                alignment = "right",
            },
            f:checkbox {
                title = "Дорисовывать чёрную рамку в таком же размере, если края не хватает",
                value = bind "padBorder",
                enabled = bind {
                    key = "borderMode",
                    transform = function(v) return v == "fixed" or v == "match_min" end,
                },
            },
        },

        f:row {
            f:static_text {
                title = "Выравнивание наклона:",
                width = 170,
                alignment = "right",
            },
            f:checkbox {
                title = "Исправлять наклон кадра по границе плёнки",
                value = bind "straighten",
            },
        },

        f:row {
            f:static_text {
                title = "Поворот верхом вверх:",
                width = 170,
                alignment = "right",
            },
            f:checkbox {
                title = "Авто-поворот 90°/180°/270° (по горизонтали/вертикали)",
                value = bind "autoRotate",
            },
        },

        f:row {
            f:static_text {
                title = "Зеркально (эмульсия):",
                width = 170,
                alignment = "right",
            },
            f:checkbox {
                title = "Отразить по горизонтали (создаст зеркальную JPEG/TIFF-копию)",
                value = bind "flipHorizontal",
            },
        },

        f:row {
            f:static_text {
                title = "Опорный край для угла:",
                width = 170,
                alignment = "right",
            },
            f:popup_menu {
                value = bind "angleSource",
                items = {
                    { title = "Авто (лучший край кадра)", value = "best" },
                    { title = "Верхняя сторона", value = "top" },
                    { title = "Нижняя сторона", value = "bottom" },
                    { title = "Левая сторона", value = "left" },
                    { title = "Правая сторона", value = "right" },
                },
                width = 250,
                enabled = bind "straighten",
            },
        },

        f:row {
            f:static_text {
                title = "Макс. угол наклона (°):",
                width = 170,
                alignment = "right",
            },
            f:slider {
                value = bind "maxAngle",
                min = 1.0,
                max = 12.0,
                width = 170,
                enabled = bind "straighten",
            },
            f:edit_field {
                value = bind "maxAngle",
                min = 1.0,
                max = 15.0,
                precision = 1,
                width_in_digits = 4,
                enabled = bind "straighten",
            },
        },

        f:row {
            f:static_text {
                title = "Чувствительность границы:",
                width = 170,
                alignment = "right",
            },
            f:slider {
                value = bind "thresholdOffset",
                min = -25,
                max = 25,
                width = 170,
            },
            f:edit_field {
                value = bind "thresholdOffset",
                min = -40,
                max = 40,
                precision = 0,
                width_in_digits = 4,
            },
        },

        f:row {
            f:static_text {
                title = "Отладка:",
                width = 170,
                alignment = "right",
            },
            f:checkbox {
                title = "Сохранять лог и превью разметки в %TEMP%\\FilmBorderCrop_Debug",
                value = bind "debugMode",
            },
        },

        f:separator { fill_horizontal = 1 },

        f:static_text {
            title = "Совет: для очень тёмных кадров уменьшите чувствительность (-5..-15), чтобы не срезало тени.",
            text_color = import("LrColor")(0.45, 0.45, 0.45),
            width_in_chars = 56,
        },
    }

    local result = LrDialogs.presentModalDialog {
        title = "Выровнять рамку плёнки",
        contents = contents,
        actionVerb = "Применить",
        cancelVerb = "Отмена",
    }

    if result == "ok" then
        prefs.borderMode = props.borderMode
        prefs.borderPct = props.borderPct
        prefs.straighten = props.straighten
        prefs.maxAngle = props.maxAngle
        prefs.thresholdOffset = props.thresholdOffset
        prefs.angleSource = props.angleSource
        prefs.filmFormat = props.filmFormat
        prefs.bwMode = props.bwMode
        prefs.bwContrast = props.bwContrast
        prefs.bwBrightness = props.bwBrightness
        prefs.autoRotate = props.autoRotate
        prefs.flipHorizontal = props.flipHorizontal
        prefs.outputMode = props.outputMode
        prefs.padBorder = props.padBorder
        prefs.debugMode = props.debugMode
        prefs.pythonPath = props.pythonPath

        Core.runOnSelection({
            borderMode = props.borderMode,
            borderPct = props.borderPct,
            straighten = props.straighten,
            maxAngle = props.maxAngle,
            thresholdOffset = props.thresholdOffset,
            angleSource = props.angleSource,
            filmFormat = props.filmFormat,
            bwMode = props.bwMode,
            bwContrast = props.bwContrast,
            bwBrightness = props.bwBrightness,
            autoRotate = props.autoRotate,
            flipHorizontal = props.flipHorizontal,
            outputMode = props.outputMode,
            padBorder = props.padBorder,
            debugMode = props.debugMode,
            pythonPath = props.pythonPath,
        })
    end
end)

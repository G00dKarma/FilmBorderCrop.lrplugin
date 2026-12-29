local Core = require "FilmBorderCropCore"

local prefs = Core.getDefaultPrefs()
Core.runOnSelection({
    borderMode = prefs.borderMode,
    borderPct = prefs.borderPct,
    straighten = prefs.straighten,
    maxAngle = prefs.maxAngle,
    thresholdOffset = prefs.thresholdOffset,
    angleSource = prefs.angleSource,
    filmFormat = prefs.filmFormat,
    bwMode = prefs.bwMode,
    bwContrast = prefs.bwContrast,
    bwBrightness = prefs.bwBrightness,
    autoRotate = prefs.autoRotate,
    flipHorizontal = prefs.flipHorizontal,
    outputMode = prefs.outputMode,
    padBorder = prefs.padBorder,
    debugMode = prefs.debugMode,
    pythonPath = prefs.pythonPath,
})

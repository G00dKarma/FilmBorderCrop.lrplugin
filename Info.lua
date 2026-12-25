return {
    LrSdkVersion = 6.0,
    LrSdkMinimumVersion = 6.0,
    LrToolkitIdentifier = "com.antigravity.filmbordercrop",
    LrPluginName = "Film Border & B&W Lab",

    VERSION = { major = 2, minor = 1, revision = 0, build = 1 },

    LrLibraryMenuItems = {
        {
            title = "Ч/Б инверсия + рамка плёнки (настройки)...",
            file = "CropDialogAction.lua",
            enabledWhen = "photosSelected",
        },
        {
            title = "Быстро: Ч/Б инверсия + рамка плёнки",
            file = "QuickCropAction.lua",
            enabledWhen = "photosSelected",
        },
    },

    LrExportMenuItems = {
        {
            title = "Ч/Б инверсия + рамка плёнки (настройки)...",
            file = "CropDialogAction.lua",
            enabledWhen = "photosSelected",
        },
        {
            title = "Быстро: Ч/Б инверсия + рамка плёнки",
            file = "QuickCropAction.lua",
            enabledWhen = "photosSelected",
        },
    },
}

--[[----------------------------------------------------------------------------
GlassBox Photo Bridge — Adobe Lightroom Classic Plugin
Version: 9.30.13

Safe one-way import of picks, rejects, labels, collections, and tags exported by GlassBox Photo.
Reads ~/.GlassBoxPhoto/catalog_actions.json (with automatic fallback to ~/.DupFinderPro).
------------------------------------------------------------------------------]]

return {
    LrSdkVersion = 6.0,
    LrSdkMinimumVersion = 6.0,
    LrToolkitIdentifier = "com.dupfinderpro.lightroom.bridge",
    LrPluginName = "GlassBox Photo Bridge",

    LrLibraryMenuItems = {
        {
            title = "Import Actions from GlassBox Photo",
            file = "ImportRejects.lua",
        },
    },

    LrExportMenuItems = {
        {
            title = "Import Actions from GlassBox Photo",
            file = "ImportRejects.lua",
        },
    },

    VERSION = { major = 9, minor = 30, revision = 13, build = 0 },
}

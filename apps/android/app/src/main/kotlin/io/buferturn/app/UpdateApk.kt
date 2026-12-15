package io.buferturn.app

import android.content.Context
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.os.Build
import java.io.File
import java.security.MessageDigest
import java.util.zip.ZipFile

internal object UpdateApk {
    @Suppress("DEPRECATION")
    private fun build(info: PackageInfo) =
        if (Build.VERSION.SDK_INT >= 28) info.longVersionCode else info.versionCode.toLong()

    private fun flags() =
        if (Build.VERSION.SDK_INT >= 28) PackageManager.GET_SIGNING_CERTIFICATES else PackageManager.GET_SIGNATURES

    @Suppress("DEPRECATION")
    private fun certificates(info: PackageInfo): List<String> {
        val signer = if (Build.VERSION.SDK_INT >= 28) info.signingInfo?.apkContentsSigners else info.signatures
        return signer.orEmpty().map {
            MessageDigest.getInstance("SHA-256").digest(it.toByteArray()).joinToString("") { b ->
                "%02x".format(java.util.Locale.ROOT, b.toInt() and 255)
            }
        }.sorted()
    }

    @Suppress("DEPRECATION")
    fun installed(context: Context): UpdateWire.Installed? {
        val info = context.packageManager.getPackageInfo(context.packageName, flags())
        return UpdateWire.installed(info.versionName ?: "", build(info))
    }

    @Suppress("DEPRECATION")
    fun verify(context: Context, file: File, manifest: UpdateWire.Manifest) {
        val manager = context.packageManager
        val present = manager.getPackageInfo(context.packageName, flags())
        val archive = manager.getPackageArchiveInfo(file.absolutePath, flags())
            ?: throw UpdateRejected("Android не подтвердил подпись APK.")
        val current = UpdateWire.installed(present.versionName ?: "", build(present))
        val archiveBuild = build(archive)
        if (archive.packageName != context.packageName || archive.versionName != manifest.version.text ||
            (manifest.build != null && archiveBuild != manifest.build) || current == null || !current.accepts(manifest.version) ||
            archiveBuild !in 1..Int.MAX_VALUE.toLong() || archiveBuild <= current.build || archive.applicationInfo?.minSdkVersion?.let { it > Build.VERSION.SDK_INT } != false ||
            !archive.splitNames.isNullOrEmpty()) {
            throw UpdateRejected("APK предназначен для другой сборки, версии или устройства.")
        }
        val currentSigners = certificates(present)
        if (currentSigners.isEmpty() || currentSigners != certificates(archive)) {
            throw UpdateRejected("Подпись APK не совпадает с установленным приложением.")
        }
        // This Android artifact is universal and the current implementation is JVM-only.
        // Allow either no JNI or a full standard Android set and an ABI supported locally.
        val standard = setOf("arm64-v8a", "armeabi-v7a", "x86", "x86_64")
        ZipFile(file).use { zip ->
            val names = linkedSetOf<String>()
            val list = zip.entries()
            var count = 0
            while (list.hasMoreElements()) {
                val entry = list.nextElement()
                if (++count > 32_000) throw UpdateRejected("APK имеет неподходящую структуру.")
                val name = entry.name
                if (name.startsWith("lib/") && name.endsWith(".so")) {
                    val components = name.split("/")
                    if (components.size != 3 || components[1] !in standard || entry.isDirectory) {
                        throw UpdateRejected("APK имеет неподходящую архитектуру.")
                    }
                    names.add(components[1])
                }
            }
            if (names.isNotEmpty() && (names != standard || Build.SUPPORTED_ABIS.none(names::contains))) {
                throw UpdateRejected("APK не соответствует универсальной сборке Android.")
            }
        }
    }

    fun cache(context: Context): File = File(context.cacheDir, "verified-update")
    val nameFormat = Regex("buferturn-[A-Za-z0-9_-]{5,48}\\.apk")
}

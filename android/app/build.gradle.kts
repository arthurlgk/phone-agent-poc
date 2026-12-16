plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "ai.luka.phoneagent"
    compileSdk = 35
    defaultConfig {
        applicationId = "ai.luka.phoneagent"
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "0.1"
        // Dev only: put a LiveKit URL and a token from scripts/make_token.py here, or read them from a settings screen.
        buildConfigField("String", "LIVEKIT_URL", "\"wss://YOUR-PROJECT.livekit.cloud\"")
        buildConfigField("String", "LIVEKIT_TOKEN", "\"\"")
    }
    buildFeatures { buildConfig = true }
    compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
    kotlinOptions { jvmTarget = "17" }
}

dependencies {
    // Check the latest version at https://github.com/livekit/client-sdk-android/releases before the first build.
    implementation("io.livekit:livekit-android:2.+")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
}

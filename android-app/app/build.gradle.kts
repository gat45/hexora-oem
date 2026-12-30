plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

val syncHarnessAssets = tasks.register<Copy>("syncHarnessAssets") {
    from("../../backend/src") { into("harness/backend/src") }
    from("../../backend/package.json") { into("harness/backend") }
    from("../../frontend") { into("harness/frontend") }
    into(layout.buildDirectory.dir("generated/harnessAssets"))
}
tasks.named("preBuild") { dependsOn(syncHarnessAssets) }

android {
    namespace = "com.hexora.harness"
    compileSdk = 35
    sourceSets.getByName("main").assets.srcDir("build/generated/harnessAssets")

    defaultConfig {
        applicationId = "com.hexora.harness"
        minSdk = 29
        targetSdk = 35
        versionCode = 1
        versionName = "1.0"
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    packaging {
        jniLibs {
            useLegacyPackaging = true
            // Ne pas stripper les symboles du moteur cloné (HTP v81 chargé par dlsym).
            keepDebugSymbols += listOf(
                "**/libnode.so",
                "**/libmobiinfer.so",
                "**/libggml*.so",
                "**/libllama*.so",
                "**/libmtmd.so",
                "**/libomni.so",
                "**/libomp.so",
                "**/libkleidiai.so",
            )
        }
    }
}

dependencies {
    implementation("com.google.mlkit:genai-prompt:1.0.0-beta2")
    implementation("com.google.mlkit:text-recognition:16.0.1")
}

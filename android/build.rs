fn main() {
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("android") {
        // cpal -> oboe-sys links libc++_static on Android, which needs libc++abi.
        println!("cargo:rustc-link-lib=c++abi");
    }
}

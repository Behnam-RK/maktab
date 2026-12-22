//! The core crate.
//! Two lines.

/// A public thing.
/// Second line.
#[derive(Debug, JsonSchema)]
pub struct Thing {
    /// A field.
    pub id: u32, // the id
}

/// Crate-private.
pub(crate) fn helper() -> u32 {
    1 // one
}

#[allow(dead_code)]
fn unused() {}
// TODO: more

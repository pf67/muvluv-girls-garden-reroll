use anyhow::{Result, bail};

/// DWM cloaking is independent of WS_VISIBLE; every nonzero flag means the
/// selected HWND is not presented. Never substitute another window implicitly.
pub fn validate_window_not_cloaked(window_id: &str, cloaked_flags: u32) -> Result<()> {
  if cloaked_flags != 0 {
    bail!("window is not capturable: DWM cloaked (flags={cloaked_flags}): {window_id}");
  }
  Ok(())
}

#[cfg(test)]
mod tests {
  use super::validate_window_not_cloaked;

  #[test]
  fn accepts_an_uncloaked_window() {
    assert!(validate_window_not_cloaked("1051570", 0).is_ok());
  }

  #[test]
  fn rejects_every_nonzero_cloak_flag_and_preserves_the_target() {
    // Application, shell and inherited flags, combinations, and future bits
    // are all non-presented HWNDs, even when IsWindowVisible returns true.
    for flags in [1, 2, 3, 4, 7, 8, u32::MAX] {
      let error = validate_window_not_cloaked("396236", flags).unwrap_err().to_string();
      assert!(error.contains("not capturable"));
      assert!(error.contains("DWM cloaked"));
      assert!(error.contains(&format!("flags={flags}")));
      assert!(error.ends_with("396236"));
    }
  }

  #[test]
  fn a_previous_uncloaked_result_does_not_authorize_a_later_cloaked_capture() {
    assert!(validate_window_not_cloaked("396236", 0).is_ok());
    assert!(validate_window_not_cloaked("396236", 2).is_err());
    assert!(validate_window_not_cloaked("396236", 0).is_ok());
  }
}

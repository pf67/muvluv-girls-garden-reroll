/// Maps compositor QPC time (100 ns units) into the sampled wall-clock domain.
/// Encoding/IPC completion time must never replace this immutable evidence time.
pub fn frame_unix_ms(frame_qpc_100ns: i64, sampled_qpc_100ns: i64, sampled_unix_ms: u64) -> u64 {
  let age_100ns = (sampled_qpc_100ns as i128 - frame_qpc_100ns as i128).max(0);
  sampled_unix_ms.saturating_sub((age_100ns / 10_000) as u64)
}

/// Converts raw QPC ticks without losing precision or overflowing multiplication.
pub fn qpc_to_100ns(counter: i64, frequency: i64) -> i64 {
  ((counter as i128 * 10_000_000) / frequency as i128) as i64
}

pub fn frame_is_fresh_for_request(frame_qpc_100ns: i64, not_before_qpc_100ns: Option<i64>) -> bool {
  match not_before_qpc_100ns {
    Some(not_before) => frame_qpc_100ns >= not_before,
    None => true,
  }
}

#[cfg(test)]
mod tests {
  use super::*;

  #[test]
  fn buffered_frame_keeps_its_capture_time_not_its_late_read_time() {
    assert_eq!(frame_unix_ms(20_000_000, 27_500_000, 1_700_000_000_750), 1_700_000_000_000);
  }

  #[test]
  fn independent_clock_samples_map_the_same_retained_frame_to_the_same_instant() {
    assert_eq!(
      frame_unix_ms(20_000_000, 27_500_000, 1_700_000_000_750),
      frame_unix_ms(20_000_000, 37_500_000, 1_700_000_001_750),
    );
  }

  #[test]
  fn clock_rounding_never_creates_a_future_frame_timestamp() {
    assert_eq!(frame_unix_ms(20_000_001, 20_000_000, 100), 100);
  }

  #[test]
  fn large_non_ten_megahertz_counters_do_not_overflow() {
    assert_eq!(qpc_to_100ns(30_000_000_000_000, 3_000_000), 100_000_000_000_000);
  }

  #[test]
  fn unread_old_pool_frames_do_not_satisfy_a_strict_fresh_capture() {
    assert!(!frame_is_fresh_for_request(100, Some(101)));
    assert!(frame_is_fresh_for_request(101, Some(101)));
    assert!(frame_is_fresh_for_request(102, Some(101)));
    assert!(frame_is_fresh_for_request(100, None));
  }
}

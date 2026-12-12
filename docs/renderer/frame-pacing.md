# Frame pacing and game speed: stub

STUB. Outline. Existing reference: [../reference/frame-rate.md](../reference/frame-rate.md).

## Outline

1. Game speed is the first metric. How a host frame-rate estimator that averaged clamped instantaneous fps read 15-23
   fps too high while the simulation ran at about half speed, and the fix (an average of the frame period, a capped
   loading freeze): game speed 47-54 % to 98 % on the same frames.
2. Present when ready, not on our own tick: frame-time spread 6.4-9.7 to 1.1-3.6 ms at the same fps.
3. Frame caps per workload, and titles whose simulation breaks above 60 fps.
4. Physics that depend on frame time (cloth, sub-steps) and the clamps that fixed them.
5. Thread quality of service: real-time class for the command threads won about 6 % on one workload; forcing the
   macOS task role made pacing worse; holding presents to the display tick made pacing worse.
6. Two frames in flight, the frame-done signal and why it protects game memory ([cpu-reads.md](cpu-reads.md)).

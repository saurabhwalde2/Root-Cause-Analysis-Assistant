-- Labels of the internal IT dataset have their own evaluation split, "it" (rca-eval --split it),
-- so dev and test keep meaning the shop's incidents.
ALTER TABLE eval.ground_truth DROP CONSTRAINT IF EXISTS ground_truth_split_check;
ALTER TABLE eval.ground_truth
  ADD CONSTRAINT ground_truth_split_check CHECK (split IN ('dev', 'test', 'it'));

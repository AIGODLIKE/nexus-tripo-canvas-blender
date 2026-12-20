/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Signature circular Tripo credit coin icon (dark-surface yellow disc or yellow-CTA black disc). */

import React from "react";
import { Zap } from "lucide-react";

interface TripoCoinProps {
  /** "yellow" for dark surfaces (yellow coin + dark bolt); "dark" for yellow CTAs (black coin + yellow bolt). */
  variant?: "yellow" | "dark";
  size?: number;
}

export const TripoCoin: React.FC<TripoCoinProps> = ({ variant = "yellow", size = 15 }) => {
  const boltSize = Math.max(8, Math.round(size * 0.62));
  return (
    <span
      className={`tripo-coin tripo-coin-${variant}`}
      style={{ width: size, height: size }}
      aria-hidden="true"
    >
      <Zap size={boltSize} fill="currentColor" strokeWidth={2.2} />
    </span>
  );
};

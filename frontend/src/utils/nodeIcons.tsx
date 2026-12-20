/* SPDX-FileCopyrightText: 2026 sunkanwei */
/* SPDX-License-Identifier: GPL-3.0-only */
/** Shared node-type icon mapper for cards, inspector, add palette, and quick-add popover. */

import React from "react";
import {
  Bone,
  Box,
  Cuboid,
  Grid2x2,
  Hexagon,
  Image as ImageIcon,
  Layers,
  LayoutGrid,
  Palette,
  Puzzle,
  Scissors,
  Send,
  Upload,
} from "lucide-react";

export function renderNodeIcon(nodeType: string, size: number): React.ReactElement {
  switch (nodeType) {
    case "upload":
      return <Upload size={size} />;
    case "blender_scene":
      return <Box size={size} />;
    case "generate_image":
      return <ImageIcon size={size} />;
    case "multiview":
      return <Grid2x2 size={size} />;
    case "hd_model":
      return <Cuboid size={size} />;
    case "smart_mesh":
      return <Hexagon size={size} />;
    case "segment":
      return <Scissors size={size} />;
    case "complete":
      return <Puzzle size={size} />;
    case "retopo":
      return <Layers size={size} />;
    case "smart_uv":
      return <LayoutGrid size={size} />;
    case "texture":
      return <Palette size={size} />;
    case "rig":
      return <Bone size={size} />;
    case "output":
      return <Send size={size} />;
    default:
      return <Cuboid size={size} />;
  }
}

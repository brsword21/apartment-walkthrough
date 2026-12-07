export interface FloorPreset {
  id: string;
  label: string;
  swatch: string;
  mi_path: string;
}

export interface WallPreset {
  id: string;
  label: string;
  swatch: string;
  mi_path: string;
}

export interface DoorActor {
  id: string;
  label: string;
  actor_path: string;
  closed_yaw: number;
  open_yaw: number;
  is_open: boolean;
}

export interface CameraPreset {
  name: string;
  label: string;
  location: [number, number, number];
  rotation: [number, number, number];
  lens_mm: number;
  dof_macro: boolean;
  focus_distance_cm: number;
  aperture: number;
}

export interface GalleryItem {
  id: string;
  label: string;
  url: string;
}

export interface ApartmentSummary {
  id: string;
  title: string;
  subtitle: string;
  mood: string;
  mapPath: string;
  building: string;
  floor: number;
  azimuth: number;
  defaultWindowView: string;
  rooms: Array<{ n: number; name: string; m2: number; outdoor: boolean }>;
}

export interface VisibleLandmark {
  name: string;
  distance_m: number;
  bearing_deg: number;
  offset_deg: number;
  side: "left" | "center" | "right";
  height_m: number;
  look: string;
}

export interface WindowViewMeta {
  building_slug: string;
  building_name: string;
  floor: number;
  eye_height_m: number;
  azimuth_deg: number;
  direction: string;
  visible_landmarks: VisibleLandmark[];
  resolved_view: {
    id: string;
    label: string;
    subtitle: string;
  };
}

export interface TourState {
  active: boolean;
  paused: boolean;
  speed: number;
  progress: number;
  shotIndex: number;
  shotLabel: string;
}

export interface WalkPose {
  x: number;
  y: number;
  z: number;
  pitch: number;
  yaw: number;
}

export interface WorkflowStage {
  id: string;
  label: string;
  status: "pending" | "running" | "done" | "failed" | "skipped";
  duration_s: number | null;
  summary: string;
}

export interface WorkflowRunState {
  apt_id: string;
  status: "running" | "completed" | "failed";
  credits_used: number;
  credits_cap: number;
  total_duration_s?: number;
  error?: string | null;
  stages: WorkflowStage[];
}

export interface AppConfig {
  aptId: string;
  apartments: ApartmentSummary[];
  signallingUrl: string;
  signallingHttpUrl: string;
  pcHost: string;
  rcConnected: boolean;
  rcWsConnected: boolean;
  sketch?: unknown;
  gpu: {
    gpu_name?: string;
    vram_used_mb?: number;
    vram_total_mb?: number;
    gpu_util_pct?: number;
  } | null;
  actors: {
    apt_id: string;
    map_path: string;
    mood: string;
    default_floor: string;
    default_wall: string;
    default_window_view?: string;
    window_view_mis?: Record<string, string>;
    walk_rects_ue?: Array<[number, number, number, number]>;
    walk_grid?: import("./walk/walkPhysics").WalkGridData;
    actors?: { cine_cam?: string; [k: string]: unknown };
    height_cm?: number;
    spawn_ue?: {
      location: [number, number, number];
      rotation: [number, number, number];
    };
    floor_presets: FloorPreset[];
    wall_presets: WallPreset[];
    doors: DoorActor[];
    cameras: CameraPreset[];
    rooms: Array<{ n: number; name: string; m2: number; outdoor: boolean }>;
  } | null;
  windowView: WindowViewMeta | null;
  gallery: GalleryItem[];
  state: {
    aptId: string;
    hour: number;
    sun: { azimuth: number; elevation: number };
    windowViewId: string;
    windowPhase: "day" | "golden" | "night";
    floorId: string;
    wallId: string;
    lights: { ceiling: boolean; kitchen: boolean; accent: boolean };
    doors: Record<string, boolean>;
    zoom: boolean;
    tour: TourState;
    compassYaw: number;
  };
}

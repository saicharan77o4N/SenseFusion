# Thermal palette investigation

The [DJI Mavic 2 Enterprise Advanced manual, page 47](https://dl.djicdn.com/downloads/Mavic_2_Enterprise_Advanced/20230921/Mavic_2_Enterprise_Advanced_User_Manual_EN.pdf#page=47) illustrates ten colour bars and states that the displayed temperature range is mapped to 256 colours in 8-bit MP4 or JPEG. This describes the camera, not the settings used for the local video. The local recording's authoritative camera and palette provenance remain unconfirmed.

Seven 640×512 decoded thermal frames, 0, 900, 1800, 2700, 3600, 4500 and 5400, were compared visually with the manual's palette chart. Purple/magenta, dark red, blue, cyan and green occur together. Rainbow 1 and Arctic are plausible visual candidates because they include several of these hues; neither can be distinguished reliably from the other or from an altered/custom rendering using this comparison. Grayscale, White Hot and Black Hot are poor visual matches. This is a qualitative comparison, not a numerical palette ranking or proof of heat ordering. No factory LUT or calibration target was available. A palette's colours can recur or be similar at separate indices; a displayed colour therefore need not uniquely identify the underlying rank. Compression, YUV-to-BGR conversion, interpolation and display-range adjustment can shift colours and introduce intermediate values. The PDF illustrations themselves are not a calibrated source LUT.

For a reproducible colour distribution, OpenCV HSV hue bins were measured on full frames (including any overlays), with saturation >= 50 and value >= 40. Hue bins are OpenCV's 0–179 range: red <10 or >=170; orange/yellow 10–34; green 35–84; cyan 85–99; blue 100–139; magenta 140–169. These are descriptive colour bins, not temperature categories.

| Frame | Red % | Magenta % | Blue % | Green + cyan % | Colour regions | Coverage % | Processing ms |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 21.91 | 69.03 | 6.55 | 1.95 | 6 | 0.079 | 14.01 |
| 900 | 23.90 | 57.80 | 15.43 | 2.16 | 9 | 0.191 | 5.32 |
| 1800 | 56.93 | 31.86 | 5.80 | 4.15 | 10 | 0.117 | 4.97 |
| 2700 | 74.10 | 14.54 | 4.60 | 5.11 | 11 | 0.201 | 5.02 |
| 3600 | 65.25 | 26.08 | 4.34 | 3.32 | 10 | 0.154 | 6.36 |
| 4500 | 40.62 | 43.68 | 10.39 | 4.12 | 15 | 0.320 | 5.91 |
| 5400 | 21.84 | 62.86 | 13.15 | 1.71 | 6 | 0.124 | 7.04 |

The last three columns describe an exploratory **colour-only** segmentation: green/cyan mask, 3×3 open/close, components >=25 pixels, coverage over the entire image. The timer includes HSV conversion, masks, morphology, components and drawing, but excludes video decoding and file writing. These are not hotspot counts or heat coverage: no validated high-intensity colour has been established, and arbitrary hue thresholds and morphology remove most raw green/cyan pixels. Green/cyan speckles and regions occur across vegetation and edges, so false heat interpretation is plausible. Original frames, colour masks, annotated regions, measurements and the exploratory script are under ignored `outputs/thermal_perception/`.

Qualitative comparison of the RGB and thermal recordings at their nominal frame 1800 and 4500 playback times shows visible orange flame in the RGB views, while thermal frames contain multiple scattered green/cyan regions. The different fields of view, unverified capture timing, occlusion and lack of spatial registration prevent assigning any individual region to a flame or demonstrating a missed hotspot. No verified high-intensity regions were available for comparison.

The default `unverified` detector configuration remains unchanged and withholds hotspot candidates. No experimental ordered palette or hotspot masks were produced: the available evidence does not establish a defensible palette order. The saved masks are explicitly labelled colour-only diagnostics. Obtain the original recording settings or an authoritative camera LUT, paired radiometric or known-temperature references, and independent temporal/spatial validation before interpreting candidate heat regions. Absolute temperatures and confirmed fire locations cannot be inferred from these outputs.

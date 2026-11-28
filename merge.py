import re
import os
import subprocess
import math
import sys
import random
import shutil
import tempfile

# Dynamic storage root detection for maximum Android compatibility
if os.path.exists("/sdcard"):
    STORAGE_ROOT = "/sdcard"
elif os.path.exists("/storage/emulated/0"):
    STORAGE_ROOT = "/storage/emulated/0"
else:
    STORAGE_ROOT = os.path.expanduser("~/storage/shared")

BASE_DIR = os.path.join(STORAGE_ROOT, "Download")
POPULAR_DIRS = [
    os.path.join(STORAGE_ROOT, "Download"),
    os.path.join(STORAGE_ROOT, "Movies"),
    os.path.join(STORAGE_ROOT, "Video"),
    os.path.join(STORAGE_ROOT, "Music"),
    os.path.join(STORAGE_ROOT, "DCIM"),
    os.path.join(STORAGE_ROOT, "Pictures"),
]

VIDEO_EXTENSIONS = ('.mp4', '.mkv', '.mov', '.avi', '.webm', '.flv', '.ts', '.m4v')
AUDIO_EXTENSIONS = ('.mp3', '.wav', '.m4a', '.aac', '.flac', '.ogg')

def natural_sort_key(s):
    """
    Sort strings with embedded numbers naturally (e.g. Ep1, Ep2, Ep10 instead of Ep1, Ep10, Ep2).
    Accurately handles complex names such as Episode_01_1080p.mp4.
    """
    return [int(text) if text.isdigit() else text.lower() for text in re.split(r'(\d+)', s)]

def is_video_file(filename, exclude_derivatives=True):
    lower = filename.lower()
    if not any(lower.endswith(ext) for ext in VIDEO_EXTENSIONS):
        return False
    if exclude_derivatives:
        excluded = ['_compressed', '_full_movie', '_part_', '_cut_', '_dubbed']
        if any(tag in lower for tag in excluded):
            return False
    return True

def is_audio_file(filename):
    lower = filename.lower()
    return any(lower.endswith(ext) for ext in AUDIO_EXTENSIONS)

def get_media_duration(filepath):
    try:
        cmd = [
            'ffprobe', '-v', 'error',
            '-show_entries', 'format=duration',
            '-of', 'default=noprint_wrappers=1:nokey=1',
            filepath
        ]
        output = subprocess.check_output(cmd, stderr=subprocess.DEVNULL).decode('utf-8', errors='ignore').strip()
        if output and output != 'N/A':
            total_sec = float(output.split()[0])
            h = int(total_sec // 3600)
            m = int((total_sec % 3600) // 60)
            s = int(total_sec % 60)
            return total_sec, f"{h:02d}:{m:02d}:{s:02d}"
    except Exception:
        pass
    return 0.0, "Unknown"

def get_audio_channels(filepath):
    """Return the channel count of the first audio stream, or 0 if none/unknown."""
    try:
        cmd = [
            'ffprobe', '-v', 'error',
            '-select_streams', 'a:0',
            '-show_entries', 'stream=channels',
            '-of', 'default=noprint_wrappers=1:nokey=1',
            filepath
        ]
        output = subprocess.check_output(cmd, stderr=subprocess.DEVNULL).decode('utf-8', errors='ignore').strip()
        if output:
            return int(output.splitlines()[0])
    except Exception:
        pass
    return 0

def dub_single_video(vid_path, aud_path, out_path, target_dir, remove_vocal=False, bg_vol=0.30):
    """Merge video with AI dubbing audio, optionally stripping center vocals to keep background sound."""
    vid_name = os.path.basename(vid_path)
    aud_name = os.path.basename(aud_path)
    use_bg_mix = False

    if remove_vocal:
        channels = get_audio_channels(vid_path)
        if channels >= 2:
            use_bg_mix = True
        elif channels == 1:
            print(f"  [!] Notice: '{vid_name}' has MONO audio (cannot strip center vocals without leaving dialogue). Using AI audio only.")
        else:
            print(f"  [!] Notice: '{vid_name}' has no original audio track. Using AI audio only.")

    if use_bg_mix:
        # Downmix to stereo so center channel maps equally to L/R, then lr>l-r cancels center dialogue
        filter_complex = (
            f"[0:a:0]aformat=channel_layouts=stereo,stereotools=mode=lr>l-r,volume={bg_vol:.2f}[bg];"
            f"[1:a:0]aformat=channel_layouts=stereo,volume=1.0[ai];"
            f"[bg][ai]amix=inputs=2:duration=shortest:normalize=0[aout]"
        )
        cmd = [
            'ffmpeg', '-i', vid_path, '-i', aud_path,
            '-filter_complex', filter_complex,
            '-map', '0:v:0', '-map', '[aout]',
            '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k',
            '-shortest', out_path, '-y'
        ]
        print(f"\n[*] Dubbing '{vid_name}' + '{aud_name}' (Remove Center Vocals + {int(round(bg_vol * 100))}% Background)...")
    else:
        cmd = [
            'ffmpeg', '-i', vid_path, '-i', aud_path,
            '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k',
            '-map', '0:v:0', '-map', '1:a:0',
            '-shortest', out_path, '-y'
        ]
        print(f"\n[*] Dubbing '{vid_name}' with '{aud_name}' (Replace Original Audio 100%)...")

    return run_ffmpeg_with_progress(cmd, [vid_path], target_dir)

def run_ffmpeg_with_progress(cmd, chunk_files, target_dir):
    total_duration = 0.0
    for f in chunk_files:
        if os.path.isabs(f):
            filepath = f
        else:
            filepath = os.path.join(target_dir, f)
        sec, _ = get_media_duration(filepath)
        total_duration += sec

    is_shell = isinstance(cmd, str)
    process = subprocess.Popen(
        cmd,
        shell=is_shell,
        stderr=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        universal_newlines=True,
        encoding='utf-8',
        errors='replace'
    )

    stderr_lines = []
    for line in process.stderr:
        stderr_lines.append(line)
        if len(stderr_lines) > 10:
            stderr_lines.pop(0)

        if "time=" in line:
            time_match = re.search(r"time=(\d{2}):(\d{2}):(\d{2}\.\d{2})", line)
            if time_match:
                h, m, s = time_match.groups()
                current_time = int(h) * 3600 + int(m) * 60 + float(s)
                if total_duration > 0:
                    percent = min(100.0, (current_time / total_duration) * 100)
                    print(f"\r⏳ [Processing... {percent:.1f}%] ", end="", flush=True)
                else:
                    print(f"\r⏳ [Processing... {h}:{m}:{s}] ", end="", flush=True)

    process.wait()
    if process.returncode == 0:
        print(f"\r✅ [Processing... 100.0%] Completed successfully!        ")
    else:
        print(f"\r❌ [Processing Failed! Exit Code: {process.returncode}]        ")
        error_msg = ""
        for err in reversed(stderr_lines):
            err_clean = err.strip()
            if err_clean and not err_clean.startswith("frame=") and not err_clean.startswith("size="):
                error_msg = err_clean
                break
        if error_msg:
            print(f"⚠️  FFmpeg Details: {error_msg}")
    return process.returncode

def resolve_folder(user_input, default_list=None):
    if not user_input:
        return None, ""

    # 1. By index from default_list
    if default_list and user_input.isdigit():
        idx = int(user_input) - 1
        if 0 <= idx < len(default_list):
            name = default_list[idx]
            return os.path.join(BASE_DIR, name), name

    # 2. Direct absolute or relative path
    if os.path.isabs(user_input) or '/' in user_input:
        norm_path = os.path.normpath(user_input)
        if os.path.exists(norm_path):
            return norm_path, os.path.basename(norm_path)
        return None, ""

    # 3. Direct child folder in BASE_DIR (Fast direct check)
    direct_base = os.path.join(BASE_DIR, user_input)
    if os.path.isdir(direct_base):
        return direct_base, os.path.basename(direct_base)

    # 4. Case-insensitive check in BASE_DIR (Fast check)
    try:
        for d in os.listdir(BASE_DIR):
            if d.lower() == user_input.lower() and os.path.isdir(os.path.join(BASE_DIR, d)):
                return os.path.join(BASE_DIR, d), d
    except Exception:
        pass

    # 5. Check in STORAGE_ROOT
    name_with_underscore = re.sub(r'\s+', '_', user_input)
    search_names = {user_input.lower(), name_with_underscore.lower()}

    try:
        for d in os.listdir(STORAGE_ROOT):
            if d.lower() in search_names and os.path.isdir(os.path.join(STORAGE_ROOT, d)):
                return os.path.join(STORAGE_ROOT, d), d
    except Exception:
        pass

    # 6. Deep search across POPULAR_DIRS (Fallback)
    for base in POPULAR_DIRS:
        if os.path.exists(base):
            for root, dirs, _ in os.walk(base, onerror=lambda e: None):
                for name in dirs:
                    if name.lower() in search_names:
                        return os.path.join(root, name), name

    return None, ""

def convert_videos_list_to_mp3(videos, src_dir, dest_dir=None):
    if not dest_dir:
        dest_dir = src_dir
    os.makedirs(dest_dir, exist_ok=True)

    total = len(videos)
    success_count = 0
    print(f"\n[*] Starting conversion for {total} video(s)...")
    print(f"📁 Destination folder: {dest_dir}")

    for idx, vid in enumerate(videos, 1):
        vid_path = os.path.join(src_dir, vid)
        base_name = os.path.splitext(vid)[0]
        out_name = f"{base_name}.mp3"
        out_path = os.path.join(dest_dir, out_name)

        cmd = [
            'ffmpeg', '-i', vid_path,
            '-vn', '-c:a', 'libmp3lame',
            '-b:a', '192k', '-ar', '44100',
            '-y', out_path
        ]
        print(f"\n[{idx}/{total}] Converting '{vid}' -> '{out_name}'...")
        returncode = run_ffmpeg_with_progress(cmd, [vid], src_dir)

        if returncode == 0:
            print(f"[+] Successfully saved: {out_name}")
            success_count += 1
        else:
            print(f"[!] Error converting {vid}")

    print(f"\n🎉 Done! Converted {success_count}/{total} video(s) to MP3.\n")
    return success_count

def select_target_folder():
    """Prompt the user to pick a target folder from Download or by path/name."""
    print("\n📂 [Available Folders in Download]:")
    try:
        folders = [f for f in os.listdir(BASE_DIR) if os.path.isdir(os.path.join(BASE_DIR, f))]
        folders.sort(key=natural_sort_key)
        for idx, f in enumerate(folders, 1):
            print(f"  [{idx}] {f}")
    except Exception as e:
        folders = []
        print(f"  [!] Cannot read directory: {e}")

    print("------------------------------------------")
    user_input = input("👉 Enter Folder NUMBER, Name, Full Path (or '0' to exit): ").strip()

    if user_input == '0' or user_input.lower() in ['exit', 'quit']:
        print("\n👋 Goodbye!\n")
        sys.exit()

    if not user_input:
        print("[!] Input cannot be empty!")
        return None, ""

    target_dir, folder_name = resolve_folder(user_input, folders)

    if not target_dir or not os.path.exists(target_dir):
        print(f"[!] Error: Could not find folder '{user_input}' anywhere!")
        return None, ""

    print(f"[+] Found Target Folder: {target_dir}")
    print("------------------------------------------")
    return target_dir, folder_name

def execute_action(choice, target_dir, folder_name):
    """Run the selected media action inside target_dir."""

    # ==========================================
    # OPTION 7: Compress Video(s)
    # ==========================================
    if choice == '7':
        all_videos = [f for f in os.listdir(target_dir) if is_video_file(f, exclude_derivatives=True)]
        if not all_videos:
            print(f"[!] No valid video files found to compress in '{target_dir}'!")
            return
            
        all_videos.sort(key=natural_sort_key)
        print("\n⚙️  Choose Compression Mode:")
        print("  [1] Compress ALL videos (Batch mode)")
        print("  [2] Select a SPECIFIC video to compress")
        
        comp_choice = input("\n👉 Choose option (1 or 2 | Default: 1): ").strip()
        
        videos_to_compress = []
        if comp_choice == '2':
            print("\n📂 [Choose Video to Compress]:")
            for idx, f in enumerate(all_videos, 1):
                print(f"  [{idx}] {f}")
            vid_input = input("\n👉 Enter video NUMBER: ").strip()
            try:
                sel_idx = int(vid_input) - 1
                if 0 <= sel_idx < len(all_videos):
                    videos_to_compress = [all_videos[sel_idx]]
                else:
                    videos_to_compress = [all_videos[0]]
            except:
                videos_to_compress = [all_videos[0]]
        else:
            videos_to_compress = all_videos
            
        print(f"\n[*] Starting compression for {len(videos_to_compress)} video(s)...")
        
        for vid in videos_to_compress:
            vid_path = os.path.join(target_dir, vid)
            base_name, ext = os.path.splitext(vid)
            out_name = f"{base_name}_compressed{ext}"
            out_path = os.path.join(target_dir, out_name)
            
            cmd = [
                'ffmpeg', '-i', vid_path,
                '-vcodec', 'libx264', '-crf', '28',
                '-preset', 'veryfast', '-c:a', 'copy',
                '-y', out_path
            ]
            
            print(f"\n[*] Compressing '{vid}' -> '{out_name}'...")
            returncode = run_ffmpeg_with_progress(cmd, [vid], target_dir)
            
            if returncode == 0:
                print(f"[+] Successfully saved: {out_name}")
            else:
                print(f"[!] Error compressing {vid}")
                
        print("\n🎉 All compression tasks completed successfully!\n")
        return

    # ==========================================
    # OPTION 6: Convert Video(s) to MP3
    # ==========================================
    if choice == '6':
        print("\n⚙️  Choose Conversion Mode:")
        print("  [1] Convert ALL videos in current folder (Batch mode)")
        print("  [2] Select a SPECIFIC video to convert")
        print("  [3] Choose ANOTHER folder to convert")
        print("  [4] Batch convert ALL SUBFOLDERS (Folder-by-Folder / ម្ដងមួយ Folder)")
        
        conv_choice = input("\n👉 Choose option (1 to 4 | Default: 1): ").strip()
        if conv_choice not in ['1', '2', '3', '4']:
            conv_choice = '1'

        # Mode 1: All in current folder (allow any video file)
        if conv_choice == '1':
            videos = [f for f in os.listdir(target_dir) if is_video_file(f, exclude_derivatives=False)]
            videos.sort(key=natural_sort_key)
            if not videos:
                print(f"[!] No valid video files found in '{target_dir}'!")
                return
            
            save_mode = input("👉 Save MP3 in SAME folder [1] or separate 'MP3' subfolder [2]? (Default: 1): ").strip()
            out_dir = os.path.join(target_dir, "MP3") if save_mode == '2' else target_dir
            convert_videos_list_to_mp3(videos, target_dir, out_dir)
            return

        # Mode 2: Specific video
        elif conv_choice == '2':
            videos = [f for f in os.listdir(target_dir) if is_video_file(f, exclude_derivatives=False)]
            videos.sort(key=natural_sort_key)
            if not videos:
                print(f"[!] No valid video files found in '{target_dir}'!")
                return
                
            print("\n📂 [Choose Video to Convert]:")
            for idx, f in enumerate(videos, 1):
                print(f"  [{idx}] {f}")
            vid_input = input("\n👉 Enter video NUMBER: ").strip()
            try:
                sel_idx = int(vid_input) - 1
                if 0 <= sel_idx < len(videos):
                    selected_video = videos[sel_idx]
                else:
                    selected_video = videos[0]
            except:
                selected_video = videos[0]
                
            save_mode = input("👉 Save MP3 in SAME folder [1] or separate 'MP3' subfolder [2]? (Default: 1): ").strip()
            out_dir = os.path.join(target_dir, "MP3") if save_mode == '2' else target_dir
            convert_videos_list_to_mp3([selected_video], target_dir, out_dir)
            return

        # Mode 3: Choose another folder
        elif conv_choice == '3':
            print("\n📂 [Available Folders in Download]:")
            try:
                available_folders = [f for f in os.listdir(BASE_DIR) if os.path.isdir(os.path.join(BASE_DIR, f))]
                available_folders.sort(key=natural_sort_key)
                for idx, f in enumerate(available_folders, 1):
                    print(f"  [{idx}] {f}")
            except:
                available_folders = []
                
            folder_input = input("\n👉 Enter Folder NUMBER, Name, or Full Path: ").strip()
            chosen_dir, chosen_name = resolve_folder(folder_input, available_folders)
            if not chosen_dir or not os.path.exists(chosen_dir):
                print(f"[!] Error: Could not find folder '{folder_input}'!")
                return
                
            videos = [f for f in os.listdir(chosen_dir) if is_video_file(f, exclude_derivatives=False)]
            videos.sort(key=natural_sort_key)
            if not videos:
                print(f"[!] No valid video files found in '{chosen_dir}'!")
                return
                
            save_mode = input("👉 Save MP3 in SAME folder [1] or separate 'MP3' subfolder [2]? (Default: 1): ").strip()
            out_dir = os.path.join(chosen_dir, "MP3") if save_mode == '2' else chosen_dir
            convert_videos_list_to_mp3(videos, chosen_dir, out_dir)
            return

        # Mode 4: Convert ALL subfolders (Folder-by-Folder)
        elif conv_choice == '4':
            try:
                subfolders = [d for d in os.listdir(target_dir) if os.path.isdir(os.path.join(target_dir, d)) and not d.startswith('.')]
            except:
                subfolders = []
            subfolders.sort(key=natural_sort_key)
            
            if not subfolders:
                print(f"[!] No subfolders found inside '{target_dir}'!")
                fallback = input("👉 Convert videos in current folder instead? [y/N]: ").strip().lower()
                if fallback == 'y':
                    videos = [f for f in os.listdir(target_dir) if is_video_file(f, exclude_derivatives=False)]
                    videos.sort(key=natural_sort_key)
                    if videos:
                        convert_videos_list_to_mp3(videos, target_dir, target_dir)
                    else:
                        print("[!] No video files found.")
                return
                
            print(f"\n📂 Found {len(subfolders)} subfolder(s) in '{folder_name}':")
            for idx, sf in enumerate(subfolders, 1):
                sf_path = os.path.join(target_dir, sf)
                try:
                    vid_count = len([f for f in os.listdir(sf_path) if is_video_file(f, exclude_derivatives=False)])
                except:
                    vid_count = 0
                print(f"  [{idx}] {sf} ({vid_count} video(s))")
                
            print("\n⚙️  Subfolder Processing Mode:")
            print("  [1] Process ALL subfolders automatically (ធ្វើម្ដងមួយ folder ទាំងអស់)")
            print("  [2] Select ONE specific subfolder to convert (ជ្រើសរើស folder មួយជាក់លាក់)")
            sub_choice = input("\n👉 Choose option (1 or 2 | Default: 1): ").strip()
            
            selected_subfolders = []
            if sub_choice == '2':
                sel_sf_input = input("👉 Enter subfolder NUMBER: ").strip()
                try:
                    s_idx = int(sel_sf_input) - 1
                    if 0 <= s_idx < len(subfolders):
                        selected_subfolders = [subfolders[s_idx]]
                    else:
                        selected_subfolders = [subfolders[0]]
                except:
                    selected_subfolders = [subfolders[0]]
            else:
                selected_subfolders = subfolders
                
            save_mode = input("👉 Save MP3 inside each folder [1] or in a separate 'MP3' subfolder [2]? (Default: 1): ").strip()
            
            total_converted_all = 0
            for sf_idx, sf in enumerate(selected_subfolders, 1):
                sf_path = os.path.join(target_dir, sf)
                try:
                    sf_videos = [f for f in os.listdir(sf_path) if is_video_file(f, exclude_derivatives=False)]
                except:
                    sf_videos = []
                sf_videos.sort(key=natural_sort_key)
                
                print(f"\n==================================================")
                print(f"📁 Folder [{sf_idx}/{len(selected_subfolders)}]: {sf} ({len(sf_videos)} video(s))")
                print(f"==================================================")
                
                if not sf_videos:
                    print(f"  [-] No video files found in '{sf}', skipping...")
                    continue
                    
                sf_out_dir = os.path.join(sf_path, "MP3") if save_mode == '2' else sf_path
                count = convert_videos_list_to_mp3(sf_videos, sf_path, sf_out_dir)
                total_converted_all += count
                
            print(f"\n🎉 ALL SUBFOLDERS COMPLETED! Total {total_converted_all} MP3(s) converted across {len(selected_subfolders)} folder(s)!\n")
            return

    # ==========================================
    # OPTION 5: Add/Replace Audio (AI Dubbing)
    # ==========================================
    if choice == '5':
        print("\n🎙️  Choose Original Audio Mode:")
        print("  [1] Replace Original Audio (ជំនួស ១០០% - លុបសំឡេងដើមទាំងស្រុង ដាក់តែ MP3 ថ្មី)")
        print("  [2] Remove Center Vocals + Mix AI Audio (លុបសំឡេងតួ ទុក Background Sound)")

        audio_mode = input("\n👉 Choose option (1 or 2 | Default: 1): ").strip()
        remove_vocal = (audio_mode == '2')
        bg_vol = 0.30
        if remove_vocal:
            vol_input = input("👉 Enter Background Sound volume % (5 to 100 | Default: 30): ").strip().rstrip('%')
            try:
                if vol_input:
                    bg_vol = max(5, min(100, int(vol_input))) / 100.0
            except Exception:
                bg_vol = 0.30

        print("\n⚙️  How would you like to match the Audio and Video?")
        print("  [1] Auto-match by EXACT NAME (e.g. vid1.mp4 & vid1.mp3)")
        print("  [2] Select Video and Audio manually from lists (Supports different folders)")
        
        dub_choice = input("\n👉 Choose option (1 or 2 | Default: 1): ").strip()
        
        if dub_choice == '2':
            all_vids = [f for f in os.listdir(target_dir) if is_video_file(f)]
            if not all_vids:
                print(f"[!] No video files found in '{target_dir}'!")
                return
                
            all_vids.sort(key=natural_sort_key)
            print("\n📂 [Step 1: Choose Video]:")
            for idx, f in enumerate(all_vids, 1):
                print(f"  [{idx}] {f}")
                
            vid_input = input("\n👉 Enter video NUMBER: ").strip()
            try:
                sel_idx = int(vid_input) - 1
                if 0 <= sel_idx < len(all_vids):
                    selected_video = all_vids[sel_idx]
                else:
                    selected_video = all_vids[0]
            except:
                selected_video = all_vids[0]
                
            print("\n🎵 [Step 2: Choose Audio (MP3)]")
            aud_dir_input = input(f"👉 Enter Folder Name containing MP3 (Press ENTER if it is in the SAME folder): ").strip()
            
            aud_target_dir = target_dir
            if aud_dir_input:
                found_aud_dir, _ = resolve_folder(aud_dir_input)
                if found_aud_dir and os.path.exists(found_aud_dir):
                    aud_target_dir = found_aud_dir
                else:
                    print(f"[!] Could not find folder '{aud_dir_input}'. Falling back to current folder.")
            
            try:
                all_audios = [f for f in os.listdir(aud_target_dir) if is_audio_file(f)]
            except:
                all_audios = []
                
            if not all_audios:
                print(f"[!] No audio files found in '{aud_target_dir}'!")
                return
                
            all_audios.sort(key=natural_sort_key)
            aud_folder_name = os.path.basename(os.path.normpath(aud_target_dir))
            print(f"\n📂 [Available Audio files in '{aud_folder_name}']:")
            for idx, f in enumerate(all_audios, 1):
                print(f"  [{idx}] {f}")
                
            aud_input = input("\n👉 Enter audio NUMBER: ").strip()
            try:
                sel_idx = int(aud_input) - 1
                if 0 <= sel_idx < len(all_audios):
                    selected_audio = all_audios[sel_idx]
                else:
                    selected_audio = all_audios[0]
            except:
                selected_audio = all_audios[0]

            vid_path = os.path.join(target_dir, selected_video)
            aud_path = os.path.join(aud_target_dir, selected_audio)
            
            base_name, _ = os.path.splitext(selected_video)
            out_name = f"{base_name}_dubbed.mp4"
            out_path = os.path.join(target_dir, out_name)
            
            returncode = dub_single_video(vid_path, aud_path, out_path, target_dir, remove_vocal=remove_vocal, bg_vol=bg_vol)
            
            if returncode == 0:
                print(f"\n[+] Saved successfully -> {out_path}\n")
            else:
                print(f"\n[!] Error processing dubbing!\n")
            return
            
        else:
            all_vids = [f for f in os.listdir(target_dir) if is_video_file(f)]
            all_audios = [f for f in os.listdir(target_dir) if is_audio_file(f)]
            
            audio_map = {os.path.splitext(a)[0].lower(): a for a in all_audios}
            
            matched_pairs = []
            for vid in all_vids:
                base_name = os.path.splitext(vid)[0]
                if base_name.lower() in audio_map:
                    matched_pairs.append((vid, audio_map[base_name.lower()]))
                    
            if not matched_pairs:
                print("[!] No matching video and audio files found!")
                print("💡 Tip: For auto-match, make sure your video and audio have the EXACT same name (e.g., episode1.mp4 & episode1.mp3).")
                return
                
            matched_pairs.sort(key=lambda pair: natural_sort_key(pair[0]))
            print(f"[*] Found {len(matched_pairs)} matching video/audio pairs.")
            
            for vid, aud in matched_pairs:
                vid_path = os.path.join(target_dir, vid)
                aud_path = os.path.join(target_dir, aud)
                out_name = os.path.splitext(vid)[0] + "_dubbed.mp4"
                out_path = os.path.join(target_dir, out_name)
                
                returncode = dub_single_video(vid_path, aud_path, out_path, target_dir, remove_vocal=remove_vocal, bg_vol=bg_vol)
                
                if returncode == 0:
                    print(f"[+] Saved -> {out_name}")
                else:
                    print(f"[!] Error processing {vid}")
                    
            print("\n🎉 All dubbing tasks completed successfully!\n")
            return

    # ==========================================
    # OPTION 4: Cut MP3 into Short Segments
    # ==========================================
    if choice == '4':
        all_mp3 = [f for f in os.listdir(target_dir) if is_audio_file(f)]
        if not all_mp3:
            print(f"[!] No audio/MP3 files found in '{target_dir}'!")
            return
            
        all_mp3.sort(key=natural_sort_key)
        print("\n📂 [Available MP3s to Cut]:")
        for idx, f in enumerate(all_mp3, 1):
            print(f"  [{idx}] {f}")
            
        aud_input = input("\n👉 Enter MP3 NUMBER or exact NAME (e.g., audio.mp3): ").strip()
        
        selected_audio = None
        if aud_input in all_mp3:
            selected_audio = aud_input
        else:
            try:
                sel_idx = int(aud_input) - 1
                if 0 <= sel_idx < len(all_mp3):
                    selected_audio = all_mp3[sel_idx]
                else:
                    selected_audio = all_mp3[0]
            except:
                selected_audio = all_mp3[0]
                
        input_file_path = os.path.join(target_dir, selected_audio)
        
        total_sec, formatted_duration = get_media_duration(input_file_path)
        print(f"\n[*] Selected MP3 Duration: {formatted_duration}")
        
        min_input = input(f"👉 Enter duration per segment in minutes (default 5): ").strip()
        try:
            base_duration_sec = int(min_input) * 60 if min_input else 300
        except:
            base_duration_sec = 300
            
        base_name, ext = os.path.splitext(selected_audio)
        output_pattern = os.path.join(target_dir, f"{base_name}_cut_%03d{ext}")
        
        cmd = [
            'ffmpeg', '-i', input_file_path,
            '-c', 'copy', '-map', '0',
            '-segment_time', str(base_duration_sec),
            '-f', 'segment', '-segment_start_number', '1',
            '-reset_timestamps', '1',
            output_pattern, '-y'
        ]
        print(f"\n[*] Cutting '{selected_audio}' into exactly {base_duration_sec//60}-min segments...")
        
        returncode = run_ffmpeg_with_progress(cmd, [selected_audio], target_dir)
        
        if returncode == 0:
            print("\n🎉 Audio successfully cut into segments!")
            print(f"📁 Saved in: {target_dir} ({base_name}_cut_001{ext} ...)\n")
        else:
            print("\n[!] Error cutting audio!\n")
            
        return

    # ==========================================
    # OPTION 3: Cut Video into Short Segments
    # ==========================================
    if choice == '3':
        all_videos = [f for f in os.listdir(target_dir) if is_video_file(f)]
        if not all_videos:
            print(f"[!] No video files found in '{target_dir}'!")
            return
            
        all_videos.sort(key=natural_sort_key)
        print("\n📂 [Available Videos to Cut]:")
        for idx, f in enumerate(all_videos, 1):
            print(f"  [{idx}] {f}")
            
        vid_input = input("\n👉 Enter video NUMBER or exact NAME (e.g., video.mp4): ").strip()
        
        selected_video = None
        if vid_input in all_videos:
            selected_video = vid_input
        else:
            try:
                sel_idx = int(vid_input) - 1
                if 0 <= sel_idx < len(all_videos):
                    selected_video = all_videos[sel_idx]
                else:
                    selected_video = all_videos[0]
            except:
                selected_video = all_videos[0]
                
        input_file_path = os.path.join(target_dir, selected_video)
        
        total_duration, formatted_duration = get_media_duration(input_file_path)
        print(f"\n[*] Selected Video Duration: {formatted_duration}")
                
        min_input = input(f"👉 Enter base duration per segment in minutes (default 10): ").strip()
        try:
            base_duration_sec = int(min_input) * 60 if min_input else 600
        except:
            base_duration_sec = 600
            
        base_name, ext = os.path.splitext(selected_video)
        output_pattern = os.path.join(target_dir, f"{base_name}_cut_%03d{ext}")
        
        print("[*] Calculating durations to generate random cut points...")
        
        segment_args = ['-segment_time', str(base_duration_sec)]
        status_msg = f"\n[*] Cutting '{selected_video}' (Standard fixed duration fallback)..."

        if total_duration > 0:
            split_points = []
            current_time = 0
            variance_limit = min(45, int(base_duration_sec * 0.2))

            while True:
                variance = random.randint(-variance_limit, variance_limit)
                step = base_duration_sec + variance
                current_time += step

                if current_time >= total_duration - (base_duration_sec * 0.3):
                    break

                split_points.append(str(current_time))

            if split_points:
                segment_args = ['-segment_times', ",".join(split_points)]
                status_msg = f"\n[*] Cutting '{selected_video}' into ~{base_duration_sec//60}-min segments (with random time variations)..."
            else:
                status_msg = f"\n[*] Cutting '{selected_video}' into {base_duration_sec//60}-min segments..."

        cmd = [
            'ffmpeg', '-i', input_file_path,
            '-c', 'copy', '-map', '0',
            '-f', 'segment', *segment_args,
            '-segment_start_number', '1',
            '-reset_timestamps', '1', '-avoid_negative_ts', 'make_zero',
            output_pattern, '-y'
        ]
        print(status_msg)
            
        returncode = run_ffmpeg_with_progress(cmd, [selected_video], target_dir)
        
        if returncode == 0:
            print("\n🎉 Video successfully cut into randomized segments!")
            print(f"📁 Saved in: {target_dir} ({base_name}_cut_001{ext} ...)\n")
        else:
            print("\n[!] Error cutting video!\n")
            
        return

    # ==========================================
    # OPTION 1 & 2: Merging Options
    # ==========================================
    all_files = [f for f in os.listdir(target_dir) if is_video_file(f, exclude_derivatives=True)]
    
    if not all_files:
        print(f"[!] No video files found to merge in '{target_dir}'!")
        return

    files = sorted(all_files, key=natural_sort_key)
    total_eps = len(files)

    print(f"\n[+] Found {total_eps} episodes ready to merge.")
    
    chunk_size = total_eps
    if choice == '2':
        chunk_input = input("👉 Enter number of episodes per part (e.g., 5): ").strip()
        if chunk_input.isdigit() and int(chunk_input) > 0:
            chunk_size = int(chunk_input)
        else:
            print("[!] Invalid number. Defaulting to Merge ALL.")

    print("\n------------------------------------------")
    
    total_parts = math.ceil(total_eps / chunk_size)
    if choice == '2':
        print(f"[*] Splitting {total_eps} episodes into {total_parts} parts...")
    else:
        print(f"[*] Merging ALL videos into ONE... Please wait...\n")
        
    for i in range(0, total_eps, chunk_size):
        part_num = (i // chunk_size) + 1
        chunk_files = files[i:i + chunk_size]
        
        if total_parts == 1:
            output_merged_file = os.path.join(target_dir, f"{folder_name}_FULL_MOVIE.mp4")
        else:
            output_merged_file = os.path.join(target_dir, f"{folder_name}_Part_{part_num}.mp4")

        # Store intermediate TS & concat list in Termux private temp dir to avoid Android Scoped Storage limits
        temp_work_dir = tempfile.mkdtemp(prefix=f"smart_merge_p{part_num}_")
        ts_dir = os.path.join(temp_work_dir, "ts")
        list_file_path = os.path.join(temp_work_dir, f"file_list_part_{part_num}.txt")
        
        try:
            os.makedirs(ts_dir, exist_ok=True)
                
            print(f"\n[*] Pre-processing Part {part_num} (Standardizing Streams & Timestamps)...")
            ts_list = []
            for idx, f in enumerate(chunk_files):
                in_path = os.path.join(target_dir, f)
                ts_path = os.path.join(ts_dir, f"{idx}.ts")
                
                # Standardize to 1 primary video and 1 primary audio stream to avoid concat mismatch
                cmd_ts = [
                    'ffmpeg', '-y', '-i', in_path,
                    '-c', 'copy',
                    '-map', '0:v:0?', '-map', '0:a:0?',
                    '-sn', '-dn',
                    ts_path
                ]
                res_ts = subprocess.run(cmd_ts, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if res_ts.returncode != 0 or not os.path.exists(ts_path) or os.path.getsize(ts_path) == 0:
                    # Fallback re-encode when source codec (e.g., VP9/AV1) cannot stream-copy into MPEG-TS
                    print(f"  [*] Re-encoding '{f}' for TS compatibility (non-H264/AAC stream)...")
                    cmd_ts_reencode = [
                        'ffmpeg', '-y', '-i', in_path,
                        '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23',
                        '-c:a', 'aac', '-b:a', '192k',
                        '-map', '0:v:0?', '-map', '0:a:0?',
                        '-sn', '-dn',
                        ts_path
                    ]
                    subprocess.run(cmd_ts_reencode, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

                if os.path.exists(ts_path) and os.path.getsize(ts_path) > 0:
                    ts_list.append(ts_path)
                else:
                    print(f"  [!] Warning: '{f}' could not be streamed cleanly into TS.")

            if not ts_list:
                print(f"[!] Error: No valid TS streams created for Part {part_num}. Skipping.")
                continue
                
            with open(list_file_path, "w", encoding="utf-8") as lf:
                for tf in ts_list:
                    escaped_tf = tf.replace("\\", "/").replace("'", "'\\''")
                    lf.write(f"file '{escaped_tf}'\n")
                    
            cmd_concat = [
                'ffmpeg', '-f', 'concat', '-safe', '0',
                '-i', list_file_path,
                '-c', 'copy', '-movflags', '+faststart',
                output_merged_file, '-y'
            ]
            
            if total_parts > 1:
                print(f"[*] Merging Part {part_num}/{total_parts} ({len(chunk_files)} episodes)...")
            else:
                print(f"[*] Merging everything together...")
                
            returncode = run_ffmpeg_with_progress(cmd_concat, chunk_files, target_dir)
            
            if returncode == 0:
                if total_parts > 1:
                    print(f"[+] Part {part_num} done! -> {output_merged_file}")
                else:
                    print(f"\n[+] Successfully merged 100%!")
                    print(f"📁 Saved at: {output_merged_file}\n")
            else:
                print(f"[!] Error merging Part {part_num}!")
        finally:
            shutil.rmtree(temp_work_dir, ignore_errors=True)

    if total_parts > 1:
         print("\n🎉 All parts merged successfully!\n")

def smart_merge_tool():
    """Main entry point: verify dependencies, choose folder, and loop actions."""
    print("\n==========================================")
    print("      🎬 ULTIMATE SMART MERGE TOOL 🎬     ")
    print("==========================================")

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        print("\n[!] Error: 'ffmpeg' or 'ffprobe' is not installed!")
        print("👉 Please install it in Termux first: pkg install ffmpeg -y\n")
        return

    target_dir, folder_name = select_target_folder()
    if not target_dir:
        return

    while True:
        print(f"\n📁 Current Folder: {target_dir}")
        print("\n⚙️  Choose Action:")
        print("  [1] Merge ALL into ONE video")
        print("  [2] Split into multiple PARTS (by episodes count)")
        print("  [3] Cut a single VIDEO into short segments (Randomized)")
        print("  [4] Cut a single MP3 into short segments (Fixed exact)")
        print("  [5] Add/Replace Audio in Video (AI Dubbing)")
        print("  [6] Convert Video(s) to MP3 (Batch, Specific, Folder-by-Folder)")
        print("  [7] Compress Video(s) (Reduce File Size)")
        print("  [8] Change Target Folder (ប្ដូរ Folder)")
        print("  [0] Exit")

        choice = input("\n👉 Choose option (1 to 8 or 0=Exit | Default: 1): ").strip()

        if choice == '0' or choice.lower() in ['exit', 'quit']:
            print("\n👋 Goodbye!\n")
            break

        if choice == '8':
            new_dir, new_name = select_target_folder()
            if new_dir:
                target_dir, folder_name = new_dir, new_name
            continue

        if choice not in ['1', '2', '3', '4', '5', '6', '7']:
            choice = '1'

        print("\n------------------------------------------")
        execute_action(choice, target_dir, folder_name)

        again = input("👉 Press ENTER to return to menu (or '0' to exit): ").strip().lower()
        if again in ['0', 'exit', 'quit']:
            print("\n👋 Goodbye!\n")
            break

if __name__ == "__main__":
    smart_merge_tool()
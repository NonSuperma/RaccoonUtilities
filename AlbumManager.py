from Raccoon.errors import *
from Raccoon.audioUtilities import *
from Raccoon.imageUtilities import *
from Raccoon.mediaUtilities import *
from Raccoon.miscUtilities import *
from Raccoon.windowsUtilities import *
from colorama import Fore, Back, Style, init
import subprocess
import shutil
from pathlib import Path

INFO = f'{Fore.LIGHTCYAN_EX}[Info]{Fore.RESET}'
INPUT = f'{Fore.LIGHTCYAN_EX}[Input]{Fore.RESET}'
MVB_CLRLN = '\r\033[2K'

FFMPEG_PATH = get_bundled_file_path('ffmpeg.exe')
FFPROBE_PATH = get_bundled_file_path('ffprobe.exe')

_original_scale_to_even = scale_to_even


def scale_to_even(path):
	try:
		p = Path(path)
	except Exception:
		return
	if not p.exists():
		return
	return _original_scale_to_even(p)


def ask_bitrate() -> int:
	while True:
		print(
			f'{INPUT} Choose the target AAC bitrate (e.g., 192k, 256k, 320k)\n'
			f'       Press {Back.BLACK}ENTER{Back.RESET} for default: {Fore.LIGHTGREEN_EX}256k{Fore.RESET} '
			f'(very high quality, ~320k MP3 equivalent)'
		)
		user_choice = input(f'{INPUT}: ').strip().lower()

		if not user_choice:
			return 256000

		if user_choice.endswith('k'):
			clean_choice = user_choice[:-1].strip()
			if clean_choice.isdigit() and int(clean_choice) > 0:
				return int(clean_choice) * 1000

		if user_choice.isdigit() and int(user_choice) > 0:
			return int(user_choice)

		print(f'{Fore.RED}Invalid input. Please enter a positive number (e.g., 256k or 256000).{Fore.RESET}')


def has_video_stream(file_path: Path) -> bool:
	cmd = [
		FFPROBE_PATH,
		'-v', 'error',
		'-select_streams', 'v:0',
		'-show_entries', 'stream=codec_type',
		'-of', 'default=noprint_wrappers=1:nokey=1',
		str(file_path)
	]
	result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
	return 'video' in result.stdout


def ask_album_name(folder_name: str) -> str:
	user_choice = input(
		f'{INFO} The selected songs are in a folder called {Fore.LIGHTMAGENTA_EX}{folder_name}{Fore.RESET}\n'
		f'       Press {Back.BLACK}ENTER{Back.RESET} to use that folder as the album name, or input the album name manually\n'
		f'       {Fore.LIGHTBLUE_EX}[]{Fore.RESET} gets converted into {Fore.LIGHTMAGENTA_EX}{folder_name}{Fore.RESET}\n'
		f'       {Fore.LIGHTBLUE_EX}--full{Fore.RESET} removes {Fore.LIGHTBLUE_EX}[Full Album]{Fore.RESET} from the final name\n'
		f'{INPUT}: '
	).strip()

	if not user_choice:
		return f"{folder_name} [Full Album]"

	if user_choice == '--full':
		return folder_name

	album_name = user_choice.replace('[]', folder_name)

	if '--full' in album_name:
		album_name = album_name.replace('--full', '').strip()
	else:
		album_name = f"{album_name} [Full Album]"

	return album_name


def extract_embedded_cover(track_path: Path, temp_folder_path: Path) -> Path:
	cover_path = temp_folder_path / 'cover_extracted.png'

	cmd = [
		FFMPEG_PATH, '-nostdin',
		'-y',
		'-v', 'error',
		'-i', str(track_path),
		'-map', '0:v:0',
		'-frames:v', '1',
		'-update', '1',
		str(cover_path)
	]

	subprocess.run(cmd, check=True, capture_output=True, text=True, encoding='utf-8')

	if not cover_path.exists():
		raise ValueError(f'Embedded cover extraction did not create "{cover_path}"')

	scale_to_even(cover_path)
	return cover_path


def get_and_scale_cover() -> Path:
	"""Prompt for a cover image, ensure it exists, scale it to even dimensions and return its Path."""
	try:
		cover_path = win_file_path('Cover', 'image')
	except MissingInputError:
		ask_exit(f'{Fore.LIGHTRED_EX}No cover selected{Fore.RESET}', timeout=10)

	if cover_path is None or not cover_path.exists():
		ask_exit(f'{Fore.RED}Cover file "{cover_path}" does not exist{Fore.RESET}', timeout=10)

	scale_to_even(cover_path)
	return cover_path


def resolve_cover_path(track_paths: list[Path], tracks_data: list[dict], temp_folder_path: Path) -> Path:
	if all(has_video_stream(path) for path in track_paths):
		first_video = tracks_data[0]['video'][0]
		print(
			f'{INFO} Embedded cover image found in all audio files!\n'
			f'{Fore.LIGHTMAGENTA_EX}'
			f"First track's album cover info:\n"
			f'------------------------------\n'
			f"Resolution: {first_video['width']}x{first_video['height']}\n"
			f"Codec name: {first_video['codec_name']}\n"
			f'------------------------------'
			f'{Fore.RESET}'
		)
		print(
			f'{INPUT} Use embedded image as cover going forward? (y/n)\n'
			f'       ("n" will let you choose the cover file manually)'
		)
		user_choice = input(f'{INPUT}: ').strip().lower()

		if user_choice == 'y':
			try:
				return extract_embedded_cover(track_paths[0], temp_folder_path)
			except subprocess.CalledProcessError as e:
				print(f'{Fore.RED}Error extracting embedded cover:{Style.RESET_ALL}\n{e.stderr}')
				print('Choose cover manually.')
			except ValueError as e:
				print(f'{Fore.RED}{e}{Style.RESET_ALL}')
				print('Choose cover manually.')

	return get_and_scale_cover()


def get_tracks() -> list[Path]:
	try:
		track_paths = win_files_path('Tracks', 'audio')
	except MissingInputError:
		ask_exit(f'{Fore.LIGHTRED_EX}No tracks selected{Fore.RESET}', timeout=10)

	if not track_paths:
		ask_exit(f'{Fore.LIGHTRED_EX}No tracks selected{Fore.RESET}', timeout=10)

	return track_paths


def run_ffmpeg(cmd: list[str], status_msg: str) -> None:
	print(f'{MVB_CLRLN}{Fore.LIGHTYELLOW_EX}{status_msg}{Fore.RESET}', end='', flush=True)
	try:
		subprocess.run(cmd, check=True, capture_output=True, text=True, encoding='utf-8')
	except subprocess.CalledProcessError as e:
		ask_exit(f'\n\n{Fore.RED}Error running ffmpeg!{Fore.RESET}\n{e.stderr}', 30)


def main():
	init(autoreset=True)

	try:
		choices_description = (
			f'{Fore.LIGHTCYAN_EX}'
			'-----------------------------------------------------------------------------------------------------------'
			f'{Fore.RESET}\n'
			'   1 - Album to MP4  - Create a single MP4 file from multiple audio files and a cover image\n'
			'   2 - Tracks to MP4 - Create separate MP4 files from one or more audio files and a cover image\n'
			'   3 - Audio to AAC  - Create M4A (AAC) files from lossless or other audio files\n'
			f'{Fore.LIGHTCYAN_EX}'
			'-----------------------------------------------------------------------------------------------------------'
			f'{Fore.RESET}'
		)

		print(choices_description)
		user_choice = input(f'{INPUT}: ').strip()
		console_clear_n(choices_description.count('\n') + 2)

		match user_choice:
			case '1':
				track_paths = get_tracks()
				folder_path = track_paths[0].parent
				temp_folder_path = folder_path / 'temp'
				temp_folder_path.mkdir(exist_ok=True)

				try:
					tracks_data = [get_media_file_data(p) for p in track_paths]
					format_names = list({td['format']['format_name'] for td in tracks_data})
					cover_path = resolve_cover_path(track_paths, tracks_data, temp_folder_path)

					can_copy_audio = len(format_names) == 1 and format_names[0] in ('mp3', 'aac')
					label = f'{format_names[0].upper()} -> MP4 (copy audio)' if can_copy_audio else (
						'Mixed formats -> MP4 (AAC)' if len(format_names) > 1 else f'{format_names[0].upper()} -> MP4 (AAC)'
					)
					print(f'{INFO} {label}')

					album_name = ask_album_name(folder_path.name)
					print(f'{INFO} Album filename chosen: {Fore.LIGHTBLUE_EX}"{album_name}"{Fore.RESET}\n')

					mp4_output_path = folder_path / f'{album_name}.mp4'
					total_duration = sum(float(td['format']['duration']) for td in tracks_data)

					if can_copy_audio:
						file_list_path = temp_folder_path / 'file_list.txt'
						with open(file_list_path, 'w', encoding='utf-8') as f:
							for track_path in track_paths:
								escaped_path = track_path.as_posix().replace("'", r"'\''")
								f.write(f"file '{escaped_path}'\n")

						cmd = [
							FFMPEG_PATH, '-y', '-nostdin',
							'-v', 'error',
							'-loop', '1',
							'-framerate', '1',
							'-i', str(cover_path),
							'-f', 'concat',
							'-safe', '0',
							'-i', str(file_list_path),
							'-map', '0:v:0',
							'-map', '1:a:0',
							'-c:v', 'libx264',
							'-tune', 'stillimage',
							'-c:a', 'copy',
							'-fflags', '+genpts',
							'-avoid_negative_ts', 'make_zero',
							'-pix_fmt', 'yuv420p',
							'-t', str(total_duration),
							'-movflags', '+faststart',
							str(mp4_output_path)
						]
					else:
						chosen_bitrate = ask_bitrate()
						input_args = []
						concat_inputs = []
						for idx, track_path in enumerate(track_paths, start=1):
							input_args.extend(['-i', str(track_path)])
							concat_inputs.append(f'[{idx}:a:0]')

						filter_complex = f"{''.join(concat_inputs)}concat=n={len(track_paths)}:v=0:a=1[aout]"

						cmd = [
							FFMPEG_PATH, '-y', '-nostdin',
							'-v', 'error',
							'-loop', '1',
							'-framerate', '1',
							'-i', str(cover_path),
							*input_args,
							'-filter_complex', filter_complex,
							'-map', '0:v:0',
							'-map', '[aout]',
							'-c:v', 'libx264',
							'-tune', 'stillimage',
							'-c:a', 'aac',
							'-b:a', str(chosen_bitrate),
							'-pix_fmt', 'yuv420p',
							'-t', str(total_duration),
							'-movflags', '+faststart',
							str(mp4_output_path)
						]

					run_ffmpeg(cmd, 'Encoding album...')
					ask_exit(f'{MVB_CLRLN}{Fore.LIGHTGREEN_EX}Done!{Fore.RESET}')
				finally:
					shutil.rmtree(temp_folder_path, ignore_errors=True)

			case '2':
				track_paths = get_tracks()
				folder_path = track_paths[0].parent
				temp_folder_path = folder_path / 'temp'
				temp_folder_path.mkdir(exist_ok=True)

				try:
					tracks_data = [get_media_file_data(p) for p in track_paths]
					format_names = list({td['format']['format_name'] for td in tracks_data})
					cover_path = resolve_cover_path(track_paths, tracks_data, temp_folder_path)

					can_copy_audio = len(format_names) == 1 and format_names[0] in ('mp3', 'aac')
					if can_copy_audio:
						print(f'{INFO} {format_names[0].upper()} -> MP4 (copy audio)')
						chosen_bitrate = None
					else:
						label = 'Mixed formats -> MP4 (AAC)' if len(format_names) > 1 else f'{format_names[0].upper()} -> MP4 (AAC)'
						print(f'{INFO} {label}')
						chosen_bitrate = ask_bitrate()

					mp4_folder_output_path = folder_path / 'mp4'
					mp4_folder_output_path.mkdir(exist_ok=True)

					for index, (track_path, track_data) in enumerate(zip(track_paths, tracks_data), start=1):
						mp4_output_path = mp4_folder_output_path / track_path.with_suffix('.mp4').name
						track_duration = track_data['format']['duration']

						audio_args = ['-c:a', 'copy'] if can_copy_audio else ['-c:a', 'aac', '-b:a', str(chosen_bitrate)]

						cmd = [
							FFMPEG_PATH, '-y', '-nostdin',
							'-v', 'error',
							'-loop', '1',
							'-framerate', '1',
							'-i', str(cover_path),
							'-i', str(track_path),
							'-map', '0:v:0',
							'-map', '1:a:0',
							'-c:v', 'libx264',
							'-tune', 'stillimage',
							*audio_args,
							'-pix_fmt', 'yuv420p',
							'-t', str(track_duration),
							'-movflags', '+faststart',
							str(mp4_output_path)
						]

						run_ffmpeg(cmd, f'Encoding... ({index}/{len(track_paths)})')

					ask_exit(f'{MVB_CLRLN}{Fore.LIGHTGREEN_EX}Done!{Fore.RESET}')
				finally:
					shutil.rmtree(temp_folder_path, ignore_errors=True)

			case '3':
				track_paths = get_tracks()
				folder_path = track_paths[0].parent
				chosen_bitrate = ask_bitrate()

				aac_output_folder_path = folder_path / 'aac'
				aac_output_folder_path.mkdir(exist_ok=True)

				for index, track_path in enumerate(track_paths, start=1):
					m4a_output_path = aac_output_folder_path / track_path.with_suffix('.m4a').name

					if has_video_stream(track_path):
						stream_args = ['-map', '0:a:0', '-map', '0:v:0', '-c:v', 'copy', '-disposition:v', 'attached_pic']
					else:
						stream_args = ['-map', '0:a:0']

					cmd = [
						FFMPEG_PATH, '-y', '-nostdin',
						'-v', 'error',
						'-i', str(track_path),
						'-map_metadata', '0',
						*stream_args,
						'-c:a', 'aac',
						'-b:a', str(chosen_bitrate),
						'-movflags', '+faststart',
						str(m4a_output_path)
					]

					run_ffmpeg(cmd, f'Encoding... ({index}/{len(track_paths)})')

				ask_exit(f'{MVB_CLRLN}{Fore.LIGHTGREEN_EX}Done!{Fore.RESET}')

			case _:
				ask_exit(f'{Fore.LIGHTRED_EX}Invalid option selected.{Fore.RESET}', timeout=10)

	except KeyboardInterrupt:
		print(f'\n{Fore.LIGHTRED_EX}Cancelled by user.{Fore.RESET}')
	except Exception as e:
		print(f'{Fore.RED}{e}{Fore.RESET}')
		input('Press Enter to continue...')


if __name__ == '__main__':
	main()
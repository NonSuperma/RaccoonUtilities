import configparser
from itertools import count
from os.path import exists
from Raccoon.windowsUtilities import *
from Raccoon.audioUtilities import *
from Raccoon.imageUtilities import *
from Raccoon.mediaUtilities import *
from Raccoon.miscUtilities import *
from Raccoon.errors import *
from rich.console import Console
from rich.panel import Panel
import validators
import sys
import json
import subprocess
from hashlib import file_digest
from pathlib import Path
import spotipy
from spotipy.oauth2 import SpotifyOAuth
from colorama import init, Fore, Back, Style, just_fix_windows_console
import requests
import os
from tqdm import tqdm
import pyperclip
import playsound3
import ctypes
from ctypes import wintypes
import re
import urllib.parse
import requests
import json

mvb_clrln = '\r\033[2K'
FFMPEG_PATH = get_bundled_file_path('ffmpeg.exe')


def subprocess_run_with_spinner(cmd, progress_message='Running...', **kwargs):
	"""
	Executes a subprocess command while displaying a terminal spinner.

	Args:
		cmd (list): The command and arguments to execute.
		progress_message (str): The text to display next to the spinner.

	Raises:
		subprocess.CalledProcessError: If the subprocess exits with a non-zero code.
	"""
	console = Console()

	kwargs.setdefault('spinner', 'dots12')
	kwargs.setdefault('spinner_style', 'yellow')
	with console.status(f'{progress_message}', **kwargs):
		process = subprocess.Popen(
			cmd,
			stdout=subprocess.PIPE,
			stderr=subprocess.STDOUT,
			text=True
		)

		stdout_text, _ = process.communicate()
		exit_code = process.returncode

	if exit_code != 0:
		raise subprocess.CalledProcessError(
			returncode=exit_code,
			cmd=cmd,
			output=stdout_text
		)


def main():
	mp3 = 'mp3'
	strip = 'strip'
	data = 'data'
	concad = 'concad'
	flactomp3 = 'flactomp3'
	mp3tomp4 = 'mp3tomp4'
	xtoflac = 'xtoflac'
	xtomp4 = 'xtomp4'
	single_flac_to_mp4 = 'single_flac_to_mp4'
	embed_image_into_flac = 'embed_image_into_flac'
	spectrogram = 'spectrogram'
	mp4_to_gif = 'mp4_to_gif'
	ffmpeg = 'ffmpeg'
	cut = 'cut'
	image_to_ico = 'iamge_to_ico'
	wiki_debug = 'wiki_debug'
	get_cover_from_flac = 'get_cover_from_flac'

	FFMPEG_PATH = get_bundled_file_path('ffmpeg.exe')

	# #######################
	MODE = ffmpeg
	# #######################

	if MODE == get_cover_from_flac:
		file_path = win_file_path()
		folder_path = file_path.parent
		cover_path = folder_path / 'extracted_cover.png'

		cmd = [
			FFMPEG_PATH, '-nostdin',
			'-y',
			'-i', str(file_path),
			'-map', '0:v:0?',
			'-frames:v', '1',
			'-update', '1',
			str(cover_path)
		]

		result = subprocess_run_with_spinner(cmd)
		
		if result.returncode != 0:
			raise RuntimeError(f"FFmpeg failed with error:\n{result.stderr}")


	if MODE == wiki_debug:

		def dump_debug_data(url):
			title = urllib.parse.unquote(url.split("/")[-1])
			api_url = "https://commons.wikimedia.org/w/api.php"
			headers = {"User-Agent": "RaccoonUtilitiesMediaFetcher/Debug"}

			params_meta = {
				"action": "query",
				"format": "json",
				"titles": title,
				"prop": "imageinfo",
				"iiprop": "extmetadata"
			}
			res_meta = requests.get(api_url, params=params_meta, headers=headers).json()

			params_html = {
				"action": "parse",
				"format": "json",
				"page": title,
				"prop": "text"
			}
			res_html = requests.get(api_url, params=params_html, headers=headers).json()

			debug_data = {
				"url": url,
				"extmetadata_response": res_meta,
				"parse_response": res_html
			}

			with open("wikimedia_debug_dump.json", "w", encoding="utf-8") as f:
				json.dump(debug_data, f, indent=4, ensure_ascii=False)

			print("Data saved to wikimedia_debug_dump.json")

		if __name__ == "__main__":
			target_url = "https://commons.wikimedia.org/wiki/File:Herdersjongen_Rijksmuseum_SK-A-1823.jpeg"
			dump_debug_data(target_url)
	if MODE == 11:
		print(count_open_windows('OBS_Output'))
	if MODE == 1:
		file_paths = win_files_path()
		downloads_path = Path.home() / 'Downloads'
		output_folder_path = downloads_path / file_paths[0].parent.parent.name

		format = 'wav'

		match format:
			case 'ogg':
				for index, file_path in enumerate(file_paths):
					folder_name = file_path.parent.name
					final_output_folder_path = output_folder_path / folder_name
					final_output_folder_path.mkdir(parents=True, exist_ok=True)
					ogg_file_path = final_output_folder_path / file_path.with_suffix('.ogg').name
					# ffmpeg -i input.flac -c:a libvorbis -q:a 5 output.ogg

					print(f'{mvb_clrln}{file_path.name} {Fore.LIGHTYELLOW_EX}({index}/{len(file_paths)})', end='', flush=True)
					cmd = ['ffmpeg', '-y',
						   '-i', file_path,
						   '-c:a', 'libvorbis',
						   '-q:a', '5',
						   '-vn',
						   ogg_file_path]
					try:
						subprocess.run(cmd, check=True, text=True, capture_output=True, encoding='utf-8')
					except subprocess.CalledProcessError as e:
						print(e.stderr)
			case 'wav':
				for index, file_path in enumerate(file_paths, start=1):
					folder_name = file_path.parent.name
					final_output_folder_path = output_folder_path / folder_name
					final_output_folder_path.mkdir(parents=True, exist_ok=True)
					wav_file_path = final_output_folder_path / file_path.with_suffix('.wav').name
					# ffmpeg -i input.flac -vn output.wav

					print(f'{Fore.LIGHTYELLOW_EX} {file_path.name} ({index}/{len(file_paths)}){Fore.RESET}')
					cmd = ['ffmpeg', '-y',
						   '-i', file_path,
						   '-vn',
						   wav_file_path]
					try:
						subprocess.run(cmd, check=True, text=True, capture_output=True, encoding='utf-8')
					except subprocess.CalledProcessError as e:
						print(e.stderr)
		print(f'{Fore.LIGHTGREEN_EX}Done!{Fore.RESET}')
	if MODE == 9:
		cover_path = win_file_path("cover")
		scale_to_even(cover_path)
		song_path = win_file_path("song")
		output_folder_path = song_path.parent
		output_file_path = output_folder_path / f"{song_path.stem}.mp4"

		subprocess.run(f'ffmpeg '
					   f'-loop 1 '
					   f'-i "{cover_path}" '
					   f'-i "{song_path}" '
					   f'-c:v libx264 '
					   f'-tune stillimage '
					   f'-c:a copy '
					   f'-pix_fmt yuv420p '
					   f'-shortest '
					   f'"{output_file_path}"')
	if MODE == 8:
		audio_path = win_file_path('audio')
		cover_path = win_file_path('cover')
		root_folder_path = audio_path.parent


		subprocess.run(f'ffmpeg '
					   f'-loglevel fatal '
					   f'-y '
					   f'-loop 1 '
					   f'-framerate 1 '
					   f'-i "{cover_path}" '
					   f'-i "{audio_path}" '
					   f'-c:v libx264 -crf 30 -tune stillimage '
					   f'-c:a copy '
					   f'-shortest -movflags +faststart -shortest '
					   f'-vf "format=yuv420p" '
					   f'-r 1 '
					   f'"{root_folder_path/"output.mp4"}"')
	if MODE == 7:

		import yt_dlp

		url = r'https://www.facebook.com/stories/1735978266482952/UzpfSVNDOjE3MzQxMDk2NTc5OTg3OTU=/?view_single=1&source=shared_permalink'

		ydl_opts = {
			'cookiesfrombrowser': ('firefox',),
			'format': 'bestvideo+bestaudio/best',
		}

		with yt_dlp.YoutubeDL(ydl_opts) as ydl:
			ydl.download([url])
	if MODE == 6:
		file_path = win_file_path()
		speed = float(input("Enter speed: "))
		new_file_path = Path(file_path.parent / (file_path.stem + f'_slowed_{speed}')).with_suffix('.mp4')
		print(new_file_path)
		subprocess.run(f'ffmpeg -i "{file_path}" -filter:v "setpts={speed}*PTS" -an "{new_file_path}"')
	if MODE == 5:
		import re

		def parse_filename(filename):
			name, ext = filename.rsplit('.', 1) if '.' in filename else (filename, '')

			matches = list(re.finditer(r'\d+', name))

			if not matches:
				return {'original': filename, 'error': 'No numbers found'}

			best_match = None
			highest_score = -1

			for m in matches:
				score = 0
				num_str = m.group()
				val = int(num_str)
				start, end = m.span()

				# --- BONUS POINTS ---

				if num_str.startswith('0') and len(num_str) > 1:
					score += 10

				if start == 0:
					score += 8

				pre_context = name[max(0, start - 3):start]
				post_context = name[end:min(len(name), end + 3)]

				if re.search(r'[_.-]\s*$', pre_context):  # Preceded by delimiter
					score += 5
				if re.search(r'^\s*[_.-]', post_context):  # Followed by delimiter
					score += 5

				# --- PENALTY POINTS ---

				if val > 30 and not num_str.startswith('0'):
					score -= 10

				if len(num_str) == 4:
					score -= 20

				if score > highest_score:
					highest_score = score
					best_match = m

			if highest_score <= 0:
				return {
					'original': filename,
					'warning': 'No valid track number identified',
					'parsed_as_text': name
				}

			prefix = name[:best_match.start()].strip(" .-_")
			track = best_match.group()
			title = name[best_match.end():].strip(" .-_")

			return {
				'original': filename,
				'prefix': prefix,
				'track': track,
				'title': title,
				'confidence_score': highest_score
			}
	if MODE == 4:
		dirs = win_dirs_path('lol')

		for d in dirs:
			print(d.name)
	if MODE == 3:
		audio_path = win_file_path('audio')
		cover_path = win_file_path('cover')
		output_path = audio_path.with_suffix('.mp4')

		scale_to_even(cover_path)

		command = [
			'ffmpeg',
			'-loop', '1',
			'-i',  cover_path,
			'-i', audio_path,
			'-c:v', 'libx264',
			'-tune', 'stillimage',
			'-movflags', '+faststart',
			'-map_metadata', '1',
			'-id3v2_version', '3', '-write_id3v1', '1',
			'-c:a', 'copy',
			'-shortest',
			'-pix_fmt', 'yuv420p',
			output_path
		]

		subprocess.run(command)
	if MODE == 2:
		file_path = Path(r'C:\Users\tobia\Downloads\cute_little_track_meant_for_club_scenes_in_imsim_videogames.aac')
		fileName = file_path.name
		final_file_path = (file_path.parent / 'stripped' / fileName).with_suffix('.mp4')
		print(final_file_path)
	if MODE == 1:
		url = 'https://www.youtube.com/watch?v=IvHH4f-x-zE&list=RDIvHH4f-x-zE&start_radio=1'
		print(url[:url.rfind('&list')])

	if MODE == image_to_ico:
		file_path = win_file_path('image')
		output_path = file_path.parent / file_path.with_suffix('.ico').name

		# f'ffmpeg -y -i "{path_to_file}" -vf "scale=256:256:force_original_aspect_ratio=decrease,pad=256:256:(ow-iw)/2:(oh-ih)/2" "{emptyName}{newExtension}"'
		cmd = [FFMPEG_PATH, '-y',
			   '-i', str(file_path),
			   '-vf', 'scale=256:256:force_original_aspect_ratio=decrease,pad=256:256:(ow-iw)/2:(oh-ih)/2',
			   str(output_path)
			   ]
		subprocess_run_with_spinner(cmd)
	if MODE == cut:
		video_path = win_file_path('video')
		output_path = video_path.parent / (str(video_path.stem) + '_cut.mp4')

		preview_and_cut(str(video_path), str(output_path))
	import subprocess

	if MODE == ffmpeg:
		FFMPEG_PATH = get_bundled_file_path('ffmpeg')
		FFPROBE_PATH = get_bundled_file_path('ffprobe')

		file_paths = win_files_path('audio')
		try:
			cover_path = win_file_path('cover')
		except Exception:
			pass

		for index, file_path in enumerate(file_paths, start=1):
			suffix = '.m4a'

			ffprobe_cmd = [
				FFPROBE_PATH,
				'-v', 'error',
				'-show_entries', 'format=duration',
				'-of', 'default=noprint_wrappers=1:nokey=1',
				str(file_path)
			]

			duration_str = subprocess.run(ffprobe_cmd, stdout=subprocess.PIPE, text=True).stdout.strip()
			duration = float(duration_str)

			folder_path = file_path.parent

			output_path = (folder_path / (file_path.stem + '_mod')).with_suffix(suffix)
			print(output_path)

			cmd = [FFMPEG_PATH, '-y',
				   '-v', 'error',
				   '-i', str(file_path),
				   '-c:a', 'aac',
				   '-b:a', '320k',
				   '-t', str(duration),
				   str(output_path)]

			print(f'index: {index}')

			subprocess_run_with_spinner(cmd)
	if MODE == mp4_to_gif:
		file_path = win_file_path()
		file_data = get_media_file_data(file_path)

		start_time = input('Start time (hh:mm:ss.ms): ')
		if start_time == '':
			start_time = '00:00:00.000'
		end_time = input('End time (hh:mm:ss.ms): ')

		speed_mod = int(input('Speed mod (%): '))
		if speed_mod == '':
			speed_mod = 1
		pts_multiplier = 100 / speed_mod

		output_path = file_path.parent / file_path.with_suffix('.gif').name

		resolution = input('Resolution (2222x2222)\n'
						   '1 = roblox_loadout(1218:974)\n: ')
		if resolution == '':
			width = file_data['video'][0]['width']
			height = file_data['video'][0]['height']
			resolution = f'{width}:{height}'
		if resolution == '1':
			resolution = f'1218:974'

		# ffmpeg -ss 2 -t 3 -i input.mp4 -vf "setpts=2.0*PTS,fps=15,scale=480:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse" -loop 0 output.gif
		# 00:00:17.833
		cmd = ['ffmpeg', '-y',
			   '-ss', str(start_time),
			   '-to', str(end_time),
			   '-i', str(file_path),
			   '-vf',
			   f'setpts={str(pts_multiplier)}*PTS,fps=45,crop={resolution},split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse',
			   '-loop', '0',
			   output_path
			   ]
		subprocess.run(cmd)
	if MODE == spectrogram:
		file_path = win_file_path('song')
		output_path = file_path.parent / 'output.png'

		command = [
			'ffmpeg',
			'-i', file_path,
			'-lavfi', 'showspectrumpic=s=1024x512:mode=combined:color=intensity:legend=1',
			output_path]

		subprocess.call(command)
	if MODE == embed_image_into_flac:
		image_path = win_file_path(filetypes='image')
		audio_paths = win_files_path(filetypes='audio')
	if MODE == xtoflac:
		audio_paths = win_file_path('audio')
		outputPath = audio_paths.with_suffix('.flac')
		outputName = outputPath.name

		subprocess.run(f'ffmpeg '
					   f'-i "{audio_paths}" '
					   f'-map 0 '
					   f'-c:a flac '
					   f'-sample_fmt s16 '
					   f'-ar 44100 '
					   f'-map_metadata 0 -id3v2_version 3 '
					   f'-c:v copy '
					   f'"{outputPath}"')
	if MODE == xtomp4:
		cover_path = win_file_path('cover')
		audio_paths = win_files_path('audio')

		extension_map = {
			"aac": "aac",
			"vorbis": "ogg",
			"opus": "opus",
			"flac": "flac",
			"mp3": "mp3",
			"pcm_s16le": "wav"
		}



		audio_data = []
		for path in audio_paths:
			audio_data.append(get_media_file_data(path))

		for index, path in enumerate(audio_paths):
			codec_name = audio_data[index]['audio'][0]['codec_name']

			bitrate = audio_data[index].get('audio', {})[0].get('bit_rate')
			print(bitrate)

			if bitrate:
				bitrate_sum = 0
				for data in audio_data:
					print(data['audio'][0]['bit_rate'])
					bitrate_sum += data['audio'][0]['bit_rate']
				bitrate_avg = bitrate_sum / len(audio_data)

			elif audio_data[0]['audio'][0]['codex_name'] == 'flac':
				...
			elif audio_data[0]['audio'][0]['codex_name'] == 'opus':
				...
		print(bitrate_sum)
		print(bitrate_avg)
		average_quality_index = 0
	if MODE == mp3tomp4:
		cover_path = win_file_path('cover', 'image')
		mp3FilesPaths = win_files_path('audio', 'audio')

		albumCoverConverted = False
		userChoice = input(f'Scale album cover to 1000x1000? Enter=No, y=Yes\n'
						   f': ')
		if userChoice == 'y':
			albumCoverConverted = True
			print(f'Converting cover...')
			cover_path = ScaleImage(cover_path, '1000:1000', remove_old=False)
			print(f'Done!')
		scale_to_even(cover_path)
		mp3FilesPaths_safe = []
		for index in range(len(mp3FilesPaths)):
			mp3FilesPaths_safe.append(Path(str(mp3FilesPaths[index]).replace("'", "")))
			mp3FilesPaths[index].rename(mp3FilesPaths_safe[index])
			print(f'Converting "{mp3FilesPaths[index]}" to .mp4...')
			subprocess.run(
				f'ffmpeg '
				f'-loglevel fatal '
					f'-y '
					f'-loop 1 '
					f'-framerate 1 '
					f'-i "{cover_path}" '
					f'-i "{mp3FilesPaths_safe[index]}" '
					f'-map 0:v:0 -map 1:a:0 '
					f'-c:v libx264 -crf 30 -tune stillimage '
					f'-c:a copy '
					f'-shortest '
					f'-movflags +faststart '
					f'-map_metadata 1 '
					f'-id3v2_version 3 -write_id3v1 1 '
					f'-vf "format=yuv420p" '
					f'-r 1 '
					f'"{Path.joinpath(mp3FilesPaths_safe[index].with_suffix(".mp4"))}"',
			)
			print('Done!')
			mp3FilesPaths_safe[index].rename(mp3FilesPaths[index])
	if MODE == flactomp3:
		flacFilePaths = win_files_path()
		flacFilePaths_safe = []
		for index in range(len(flacFilePaths)):
			flacFilePaths_safe.append(Path(str(flacFilePaths[index]).replace("'", "")))
			flacFilePaths[index].rename(flacFilePaths_safe[index])

		folderPath = flacFilePaths[0].parent
		folderName = folderPath.name
		with open(f'{folderPath}\\temp_audio_list.txt', 'w+', encoding='utf-8') as f:
			for file_path in flacFilePaths_safe:
				f.write(f"file '{str(file_path).replace("'", "")}'\n")

		print(f'Concading "{folderName}.flac"...')
		ffmpegOutput_concad = subprocess.run(f'ffmpeg '
											 f'-y '
											 f'-loglevel fatal '
											 f'-f concat '
											 f'-safe 0 '
											 f'-i "{folderPath}\\temp_audio_list.txt" '
											 f'-c copy '
											 f'"{folderPath}\\{folderName}.flac"',
											 capture_output=False)
		print(f'Done!\n')
		Path(f'{folderPath}\\temp_audio_list.txt').unlink()
		os.makedirs(Path.joinpath(folderPath, 'mp3'), exist_ok=True)
		print(f'Encoding to mp3 320kbps...')
		subprocess.run(f'ffmpeg '
					   f'-y '
					   f'-loglevel fatal '
					   f'-i "{folderPath}\\{folderName}.flac" '
					   f'-map_metadata 0 '
					   f'-id3v2_version 3 -write_id3v1 1 '
					   f'-c:a libmp3lame -b:a 320k '
					   f'"{folderPath}\\mp3\\{str(folderName.replace('[16-bit 44.1kHz]', '').replace('[24-bit 44.1 kHz]', '')) + ' [320kbps]'}.mp3"'
					   )
		for index in range(len(flacFilePaths)):
			flacFilePaths_safe[index].rename(flacFilePaths[index])
	if MODE == concad:
		flacFilePaths = win_files_path()
		folderPath = flacFilePaths[0].parent
		folderName = folderPath.name
		with open(f'{folderPath}\\temp_audio_list.txt', 'w') as f:
			for file_path in flacFilePaths:
				f.write(f"file '{file_path}'\n")
		print(folderPath)
		print(f'Concading "{folderName}.flac"...')
		ffmpegOutput_concad = subprocess.run(f'ffmpeg '
											 f'-y '
											 #f'-loglevel fatal '
											 f'-f concat '
											 f'-safe 0 '
											 f'-i "temp_audio_list.txt" '
											 f'"{folderPath}\\{folderName}.txt"',
											 capture_output=False)
		print(f'Done!\n')
		Path(f'{folderPath}\\temp_audio_list.txt').unlink()
	if MODE == mp3:
		for songPath in win_files_path():
			print(f'Processing {songPath}...')

			folderPath = songPath.parent
			outputPath = Path.joinpath(folderPath, 'mp3', songPath.name)
			os.makedirs(Path.joinpath(folderPath, 'mp3'), exist_ok=True)
			bitrate = input('Enter the bitrate: ')
			if 'k' in bitrate:
				bitrate = float(bitrate.replace('k', ''))*1000
			subprocess.run(f'ffmpeg '
						   f'-y '
						   f'-loglevel fatal '
						   f'-i "{songPath}" '
						   f'-map_metadata 0 '
						   f'-id3v2_version 3 -write_id3v1 1 '
						   f'-c:a libmp3lame -b:a {str(bitrate)} '
						   f'"{outputPath.with_suffix('.mp3')}"'
						   )
			print(f'{Fore.LIGHTGREEN_EX}Done!{Fore.RESET}')
	if MODE == data:
		file_path = win_file_path()
		data = get_media_file_data(file_path)
		with open('data.json', 'w') as f:
			f.write(json.dumps(data, indent=4))
	if MODE == strip:
		file_paths = win_files_path()

		extension_map = {
			"aac": "aac",
			"vorbis": "ogg",
			"opus": "opus",
			"flac": "flac",
			"mp3": "mp3",
			"pcm_s16le": "wav"
		}

		for file_path in file_paths:
			print(f'Processing {file_path}...')
			fileData = get_media_file_data(file_path)
			fileName = file_path.name

			codec = fileData['audio'][0]['codec_name']
			print(codec)
			final_ext = '.' + str(extension_map.get(codec, codec))
			final_file_path = (file_path.parent / 'stripped' / fileName).with_suffix(final_ext)
			final_file_dir = final_file_path.parent
			os.makedirs(final_file_dir, exist_ok=True)

			command = [
				'ffmpeg',
				'-i', file_path,
				'-c:a', 'copy',
				final_file_path
			]

			subprocess.run(command, capture_output=False)
	if MODE == single_flac_to_mp4:

		def get_duration(file_path):
			cmd = [
				'ffprobe',
				'-v', 'error',
				'-show_entries', 'format=duration',
				'-of', 'default=noprint_wrappers=1:nokey=1',
				str(file_path)
			]
			result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
			return float(result.stdout.strip())

		def has_video_stream(file_path):
			cmd = [
				'ffprobe',
				'-v', 'error',
				'-select_streams', 'v:0',
				'-show_entries', 'stream=codec_type',
				'-of', 'default=noprint_wrappers=1:nokey=1',
				str(file_path)
			]
			result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
			return 'video' in result.stdout

		file_paths = win_files_path()
		for file_path in file_paths:
			print(f'Processing {file_path}...')
			duration = get_duration(file_path)

			if has_video_stream(file_path):
				subprocess.run(f'ffmpeg '
							   f'-y '
							   f'-i "{file_path}" '
							   f'-map 0:v -map 0:a '
							   f'-c:v libx264 -crf 30 -tune stillimage '
							   f'-c:a libmp3lame '
							   f'-b:a 320k '
							   f'-pix_fmt yuv420p '
							   f'-vf "loop=-1:1:0,fps=10" '
							   f'-r 10 '
							   f'-t {duration} '
							   f'-movflags +faststart '
							   f'-disposition:v:0 0 '
							   f'"{file_path.with_suffix(".mp4")}"')
			else:
				image_path = win_file_path('Cover')
				scale_to_even(image_path)
				subprocess.run(f'ffmpeg '
							   f'-y '
							   f'-loop 1 '
							   f'-i "{image_path}" '
							   f'-i "{file_path}" '
							   f'-map 0:v -map 1:a '
							   f'-c:v libx264 -crf 30 -tune stillimage '
							   f'-c:a libmp3lame '
							   f'-b:a 320k '
							   f'-pix_fmt yuv420p '
							   f'-r 10 '
							   f'-t {duration} '
							   f'-movflags +faststart '
							   f'-disposition:v:0 0 '
							   f'"{file_path.with_suffix(".mp4")}"')
			print(f'Done!\n')


if __name__ == '__main__':
	main()
	playsound3.playsound(r'SourceFiles/au5-1.mp3')

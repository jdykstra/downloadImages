#!/usr/bin/env python3
# encoding: utf-8
'''
downloadImages -- Download images from a DCF volume such as an SD card.

@author:     John Dykstra

@copyright:  2017-2024 John Dykstra. All rights reserved.

@license:    MIT

@contact:    jdykstra72@gmail.com
   
'''


'''
    We try to be filesystem-case-sensitive-agnostic.  The case of source filenames and extensions is preserved in
    the destination directory, but we don't allow multiple destination files that differ only in case.
'''

import datetime
import os
import shutil
import subprocess
import sys
import traceback
from argparse import ArgumentParser, RawDescriptionHelpFormatter

import colorama
from colorama import Fore, Style

from . import __version__
from .apppaths import LIGHTROOM_APP
from .download import copy_image_files
from .resolve_integration import ResolveError, ingestMotionClips
from .sourceimages import CliError, SourceImage, find_source_images, find_source_volume, STILL_FILE_TYPES, MOTION_FILE_TYPES
from .util import play_notification_sound, play_warning_pause_sound

__title__ = "downloadImages"
__author__ = "John Dykstra"
__copyright__ = "2017-2025 John Dykstra. All rights reserved."
__license__ = "MIT"
__contact__ = "jdykstra72@gmail.com"


DEBUG: bool = False
if DEBUG:
    import pdb
    import traceback


def _print_warning(message: str) -> bool:
    print(Fore.RED + f"WARNING: {message}" + Style.RESET_ALL)
    return True


def _file_type_count_from_dir(directory: str) -> dict[str, int]:
    """Count still/motion files already present in a destination directory.

    Downloaded files are copied flat into the destination directory, so a
    flat scan is enough.  This lets --post-only work without the image
    database that a download would have created.
    """
    counts: dict[str, int] = {}
    known_types = STILL_FILE_TYPES + MOTION_FILE_TYPES
    with os.scandir(directory) as entries:
        for entry in entries:
            if not entry.is_file():
                continue
            ext = os.path.splitext(entry.name)[1].lstrip(".").upper()
            if ext in known_types:
                counts[ext] = counts.get(ext, 0) + 1
    return counts


def _wait_for_ingest_confirmation() -> bool:
    prompt = (
        Fore.YELLOW
        + "Warnings were shown during download. Enter 'ok' to continue with Lightroom/Resolve ingest: "
        + Style.RESET_ALL
    )

    play_warning_pause_sound()

    while True:
        try:
            if input(prompt).strip().lower() == "ok":
                return True
            print("Please enter 'ok' to continue.")
        except (EOFError, KeyboardInterrupt):
            print("\nAborting post-processing ingest.")
            return False


def _do_download(args, destination_dirs):
    caffeinateProcess = None
    warnings_shown = False
    if 'darwin' in sys.platform:
        caffeinateProcess = subprocess.Popen(('caffeinate', '-i'))

    try:
        # Find the source volume.  We can only handle one.
        source_vols = find_source_volume()
        if (len(source_vols) < 1):
            raise CliError("Could not find a DCF volume.")
        if (len(source_vols) > 1):
            raise CliError("More than one DCF volume found.")
        source_vol = source_vols[0]

        # Ennumerate image files on the source volume.
        image_db = find_source_images(source_vol[1], args.download_locked_only)

        for ext, count in image_db.file_type_count.items():
            if count > 0:
                print(f"{count} {ext} files found.")
        if image_db.locked_file_count > 0:
            print(f"{image_db.locked_file_count} files are locked.")
        elif args.download_locked_only:
            warnings_shown = _print_warning(" Downloading locked files only, but no locked files found.")
        print(f"{len(image_db.db)} images (potentially in multiple files) found on {source_vol[0]}.")
        print(f"Total size of files to transfer: {image_db.total_to_transfer / 1_073_741_824:.2f} GB.")
        
        # Check free space on each destination volume
        min_required = image_db.total_to_transfer + 200 * 1024 * 1024  # 200 MB buffer
        insufficient_space = []
        for dest in destination_dirs:
            # Find the nearest existing parent directory to check free space.
            # This is more robust than scanning for mount points, especially on Windows
            # where os.path.ismount() can fail on non-existent paths.
            check_path = os.path.abspath(dest)
            while not os.path.exists(check_path):
                parent = os.path.dirname(check_path)
                if parent == check_path:
                    break
                check_path = parent

            try:
                usage = shutil.disk_usage(check_path)
                if usage.free < min_required:
                    warnings_shown = _print_warning(
                        f" Not enough free space on destination volume for {dest}. Required: {(min_required/1_073_741_824):.2f} GB, Available: {(usage.free/1_073_741_824):.2f} GB."
                    )
                    insufficient_space.append(dest)
            except Exception as e:
                warnings_shown = _print_warning(f" Could not determine free space for {dest}: {e}")
                insufficient_space.append(dest)

        if insufficient_space:
            while True:
                user_input = input(Fore.YELLOW + f"One or more destination volumes may not have enough space. Do you want to continue anyway? (y/N): " + Style.RESET_ALL).strip().lower()
                if user_input in ("y", "yes"):
                    break
                elif user_input in ("n", "no", ""):
                    print(Fore.RED + "Aborting due to insufficient space on destination volume(s)." + Style.RESET_ALL)
                    play_notification_sound()
                    return None, warnings_shown
        if image_db.rollover_occurred_prefixes:
            warnings_shown = _print_warning(
                " Image numbers rolled over for camera prefixes: " + ", ".join(image_db.rollover_occurred_prefixes)
            )
        elif image_db.near_rollover_prefixes:
            warnings_shown = _print_warning(
                " Image numbers are nearing the rollover point for camera prefixes: " + ", ".join(image_db.near_rollover_prefixes)
            )
        images = image_db.db

        # If we're supposed to delete the source images, make sure that we can.
        if (args.delete and not os.access(source_vol[1], os.W_OK)):
            raise CliError("Source volume is read-only and delete option is set.")

        # Create the destination directories.
        # If a destination directory already exists, accept that silently.
        for d in destination_dirs:
            if not os.path.isdir(d):
                os.makedirs(d)
        
        # Copy the image files from the source to the destinations and create the sidecar files.
        skipped_count = copy_image_files(images, destination_dirs, args.description, image_db.total_to_transfer, args.download_locked_only, args.delete)
        if skipped_count > 0:
            print(f"{skipped_count} destination files already existed and were skipped.")

        # Delete the source files.
        if args.delete:
            print(f"Deleting images from {source_vol[0]}.\n")
            def _handle_rmtree_error(func, path, exc_info):
                """
                Error handler for shutil.rmtree() on Windows.
                On Windows, shutil.rmtree() can fail with "directory not empty" (WinError 145)
                even when the directory is actually empty, possibly due to file handles or
                Windows-specific directory attributes. This handler gracefully handles that case.
                """
                import errno
                if exc_info[0] is OSError and exc_info[1].errno == errno.EACCES:
                    # Permission denied - try to change permissions and retry
                    import stat
                    os.chmod(path, stat.S_IWUSR | stat.S_IREAD)
                    func(path)
                # For WinError 145 or other errors, just continue (directory is effectively empty)
            
            shutil.rmtree(source_vol[1], onerror=_handle_rmtree_error)

        # Flush Mac OS disk caches to guard against external disks being disconnected, power failures, etc.
        # We assume that Windows disks are configured to flush to hardware after every write.
        if 'darwin' in sys.platform:
            subprocess.run(["sync"], check=True)

        # On Mac OS, unmount the source volume.  We assume that Windows disks are configured to
        # flush to hardware after every write.
        if 'darwin' in sys.platform:
            subprocess.run(["diskutil", "unmount", os.path.join(
                "/Volumes", source_vol[0])], check=True)
            ejected = True
            if ejected:
                print(f"{source_vol[0]} ejected.")
            else:
                    print(
                        f"ERROR - Could not eject {source_vol[0]}!")
    finally:
        if caffeinateProcess != None:
            caffeinateProcess.terminate()

    now = datetime.datetime.now()
    date_str = now.strftime("%m/%d/%Y")
    time_str = now.strftime("%I:%M %p").lstrip('0')
    play_notification_sound()
    print(f"All images successfully downloaded. ({date_str} {time_str})")
    return image_db, warnings_shown


#  CLI Interface
def main(argv: list[str] | None = None) -> int:

    # Command line options.
    if argv is None:
        argv = sys.argv
    else:
        sys.argv.extend(argv)

    program_name = os.path.basename(sys.argv[0])
    program_version = f"v{__version__}"
    program_version_message = f"%(prog)s {program_version}"
    program_shortdesc = __doc__.split("\n")[1]
    program_license = f'''{program_shortdesc}

  Copyright 2017-2025 John Dykstra. All rights reserved.

  Licensed under the MIT License.
  Distributed on an "AS IS" basis without warranties
  or conditions of any kind, either express or implied.

USAGE
'''

    colorama.init()
    if sys.platform not in ["darwin", "win32"]:
        sys.stderr.write("Only Mac OS and Windows are supported.")

    try:
        # Setup argument parser
        parser = ArgumentParser(
            description=program_license, formatter_class=RawDescriptionHelpFormatter)
        parser.add_argument("-v", "--verbose", dest="verbose", action="count",
                            default=0, help="set verbosity level [default: %(default)s]")
        parser.add_argument("-t", "--tag", dest="tag", default="Downloaded Images",
                            help="Tag used as destination directory name. [default: %(default)s]")
        parser.add_argument("-d", "--description", dest="description",
                            help="Description saved in each photo's sidecar.")
        parser.add_argument("-L", "--locked-only", dest="download_locked_only",
                            action='store_true', help="Only download locked files.")
        parser.add_argument("-D", "--delete", dest="delete", action='store_true',
                            help="Delete files from card after successful download.")
        parser.add_argument("-a", "--automate", dest="automate",
                            action='store_true', help="Import all images into Lightroom and motion clips into DaVinci Resolve.")
        parser.add_argument("-p", "--post-only", dest="post_only", action='store_true',
                            help="Skip copying and only perform post-processing steps (implies --automate).")
        parser.add_argument('-V', '--version', action='version',
                            version=program_version_message)
        parser.add_argument("destinations", nargs='+',
                            help="Destination directories for images;  at least one required.")

        # Process arguments
        args = parser.parse_args(argv[1:])

        if args.verbose > 0:
            print("Verbose mode on")

        # Do sanity checks on argument values.
        # Make sure the path to each destination directory exists.  This helps prevent a misplaced tag
        # or description from being interpreter as yet another destination.
        for path in args.destinations:
            # On Windows, paths without an explicit drive letter (e.g. "/" or "\foo") are
            # silently resolved against the current drive.  This is almost always a shell
            # quoting accident (e.g. "D:\path"/ in PowerShell appends "/" as a separate
            # argument).  Catch it early so the user gets a clear error instead of a
            # confusing free-space warning on the wrong volume.
            if sys.platform == "win32" and not os.path.splitdrive(path)[0]:
                print(
                    f"Error:  Destination path \"{path}\" has no drive letter. "
                    "On Windows, all destination paths must include an explicit drive letter (e.g. H:\\\\...).")
                play_notification_sound()
                return 2
            if not os.path.exists(path):
                print(
                    f"Error:  Destination path \"{path}\" doesn't exist.")
                play_notification_sound()
                return 2
        if args.download_locked_only and args.delete:
            print("Error:  Delete and locked-only options are mutually exclusive.")
            play_notification_sound()
            return 2

        # Compute the destination directory names.
        destination_dirs = []
        today = datetime.date.today()
        dir_name = str(today.month) + "-" + str(today.day) + " " + args.tag
        for dest_path in args.destinations:
            destination_dirs.append(os.path.abspath(os.path.join(dest_path, dir_name)))

        # Download source images to the destination(s).
        if not args.post_only:
            image_db, warnings_shown = _do_download(args, destination_dirs)
            if image_db is None:
                return 2
            file_type_count = image_db.file_type_count
        else:
            # No download means no image database; work out what is already
            # in the (first) destination directory instead.  Both Lightroom
            # and Resolve ingest from that directory.
            warnings_shown = False
            if not os.path.isdir(destination_dirs[0]):
                print(
                    f"Error:  Destination directory \"{destination_dirs[0]}\" doesn't exist; "
                    "nothing to post-process.")
                play_notification_sound()
                return 2
            file_type_count = _file_type_count_from_dir(destination_dirs[0])

        has_stills = any(ext in STILL_FILE_TYPES for ext in file_type_count)
        has_motions = any(ext in MOTION_FILE_TYPES for ext in file_type_count)
        should_automate_post_processing = (args.automate or args.post_only) and (has_stills or has_motions)

        if warnings_shown and should_automate_post_processing:
            if not _wait_for_ingest_confirmation():
                return 2

        # Launch Lightroom to ingest all image files.  This will run asynchronously.
        # We do this even if there are no still images, because we use LightRoom
        # to track motion files, too.
        if should_automate_post_processing:
            print(f"Ingesting all images to Lightroom...")
            if 'darwin' in sys.platform:
                os.system("open -a \"" + LIGHTROOM_APP + "\" \"" +
                          os.path.join(args.destinations[0], dir_name) + "\"")
            else:
                os.system("start \"\" \"" + LIGHTROOM_APP + "\" \"" +
                          os.path.join(args.destinations[0], dir_name) + "\"")

        # Launch DaVinci Resolve to ingest all motion clips.  This will run asynchronously.
        if should_automate_post_processing and has_motions:
            print(f"Ingesting motion to Resolve project {args.tag}...")
            today = datetime.date.today()
            day_stamp = str(today.month) + "-" + str(today.day)
            try:
                ingestMotionClips(args.tag, day_stamp, args.description, destination_dirs[0])
            except ResolveError as e:
                print("Error: Could not ingest motion files to Resolve.")
                print(f"Error: {e}")
                return 1
            print(f"Ingesting motion completed.")

        return 0
        
    except KeyboardInterrupt as e:
        print("Keyboard interrupt: " + repr(e))
        return 2
    except CliError as e:
        print(e)
        play_notification_sound()
        indent = len(program_name) * " "
        sys.stderr.write(program_name + ": " + repr(e) + "\n")
        sys.stderr.write(indent + "  for help use --help\n")    
        return 2
    except Exception as e:
        extrype, value, tb = sys.exc_info()
        traceback.print_exc()
        print("Exception caught")
        traceback.print_tb(sys.exc_info()[2])
        if DEBUG:
            pdb.post_mortem(tb)
        if DEBUG:
            raise(e)       
        return 2

if __name__ == "__main__":
    sys.exit(main())
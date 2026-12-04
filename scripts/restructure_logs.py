import os
import shutil

import pandas as pd


def merge_csv_files(src_file, dest_file):
    """Merge two CSV files assuming they have unique timestamps."""
    src_data = pd.read_csv(src_file)
    dest_data = pd.read_csv(dest_file)
    merged_data = pd.concat([dest_data, src_data]).drop_duplicates(subset='timestamp').sort_values(by=['timestamp'])
    merged_data.to_csv(dest_file, index=False)


def move_files_and_merge(src_folder, dest_folder):
    """Recursively move CSV files from source to destination and merge if necessary."""
    for id in os.listdir(src_folder):
        id_folder = os.path.join(src_folder, id)
        for file in os.listdir(id_folder):
            if not file.endswith('.csv') and "-" not in file and len(file) != 14: continue
            year, month, day = file[:-4].split("-")
            src_file_path = os.path.join(id_folder, file)
            dest_folder_path = os.path.join(dest_folder, year, month, day)
            dest_file_path = os.path.join(dest_folder_path, id+".csv")

            if not os.path.exists(dest_folder_path):
                os.makedirs(dest_folder_path)
            if os.path.exists(dest_file_path):
                merge_csv_files(src_file_path, dest_file_path)
            else:
                shutil.move(src_file_path, dest_file_path)

        if not os.listdir(id_folder):
            os.rmdir(id_folder)


def restructure_logging():
    src_folder = 'logging_by_id'  # Specify the source folder
    dest_folder = 'logging'  # Specify the destination folder

    if not os.path.exists(dest_folder):
        os.makedirs(dest_folder)

    move_files_and_merge(src_folder, dest_folder)
    # do through every file one by one and move it to the new location
    # if a file already exists in that location DO NOT move it
    # instead, merge the two csv files (unique timestamps?)

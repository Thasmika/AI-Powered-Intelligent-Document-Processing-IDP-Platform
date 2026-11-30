import os
import shutil
from pathlib import Path
from datetime import datetime
import sys

# Add the project root to sys.path so we can import src.config and models
project_root = Path(__file__).resolve().parent.parent
sys.path.append(str(project_root))

from src.config import settings
from src.database.session import SessionLocal
from src.database.models import DocumentProcess

def migrate():
    efl_dir = settings.EFL_DOCUMENTS_DIR
    if not efl_dir.exists():
        print("EFL Documents directory does not exist.")
        return

    db = SessionLocal()
    
    # Find all gate pass folders directly under data/efl_documents/
    # (they don't have subdirectories for date)
    folders_to_move = []
    for item in efl_dir.iterdir():
        if item.is_dir():
            # If the folder name looks like a year (e.g. 2026), skip it.
            # Otherwise it's an old Gate Pass folder.
            if len(item.name) == 4 and item.name.isdigit():
                continue
            folders_to_move.append(item)
            
    if not folders_to_move:
        print("No folders found that need migration.")
        db.close()
        return

    print(f"Found {len(folders_to_move)} folders to migrate.")
    
    for folder in folders_to_move:
        # Determine the date to use based on the folder's creation/modification time.
        stat = folder.stat()
        created_time = stat.st_ctime
        dt = datetime.fromtimestamp(created_time)
        
        date_path = dt.strftime("%Y/%m/%d")
        relative_path = f"{date_path}/{folder.name}"
        
        new_target = efl_dir / relative_path
        
        if new_target.exists():
            print(f"Warning: target {new_target} already exists! Skipping {folder.name}")
            continue
            
        print(f"Moving {folder.name} -> {relative_path}")
        
        # Ensure parent directories exist (like 2026/10/09)
        new_target.parent.mkdir(parents=True, exist_ok=True)
        
        # Move the folder physically
        shutil.move(str(folder), str(new_target))
        
        # Update database with the new relative path
        record = db.query(DocumentProcess).filter(
            (DocumentProcess.id == folder.name) | (DocumentProcess.gate_pass_no == folder.name)
        ).first()
        
        if record:
            record.folder_path = relative_path
            db.commit()
            print(f"  -> Updated DB record for {folder.name}")
        else:
            print(f"  -> No DB record found for {folder.name}. Startup recovery will handle it.")

    db.close()
    print("Migration complete!")

if __name__ == "__main__":
    migrate()

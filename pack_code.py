import os

# Target directories strictly based on the AI Capstone Project Final PDF.pdf blueprint
TARGET_DIRS = ["backend/app", "frontend/src"]
OUTPUT_FILE = "full_codebase.txt"

# Files and directories to completely ignore
IGNORE_DIRS = {"node_modules", ".next", "__pycache__", ".git", "venv", "env"}
IGNORE_FILES = {".env", "package-lock.json", ".gitignore"}
ALLOWED_EXTENSIONS = {".py", ".ts", ".tsx", ".json"}

def pack_codebase():
    with open(OUTPUT_FILE, "w", encoding="utf-8") as outfile:
        for target_dir in TARGET_DIRS:
            if not os.path.exists(target_dir):
                print(f"Skipping {target_dir} - not found.")
                continue
                
            for root, dirs, files in os.walk(target_dir):
                # Remove ignored directories from the walk
                dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
                
                for file in files:
                    if file in IGNORE_FILES:
                        continue
                        
                    ext = os.path.splitext(file)[1]
                    if ext not in ALLOWED_EXTENSIONS:
                        continue
                        
                    file_path = os.path.join(root, file)
                    
                    try:
                        with open(file_path, "r", encoding="utf-8") as infile:
                            content = infile.read()
                            
                        # Write clear headers for the AI to read
                        outfile.write(f"\n{'='*60}\n")
                        outfile.write(f"FILE: {file_path}\n")
                        outfile.write(f"{'='*60}\n\n")
                        outfile.write(content)
                        outfile.write("\n")
                    except Exception as e:
                        print(f"Error reading {file_path}: {e}")

    print(f"Codebase successfully packed into {OUTPUT_FILE}!")

if __name__ == "__main__":
    pack_codebase()
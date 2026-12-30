"""Terminals and the commands an engineer uses."""
import pytest

from flugs.agent import READY, terminal_text
from flugs.fits import Fit, harsh

STOPS = ["pkill -f vllm", "kill -9 1234", "sudo systemctl stop vllm", "docker stop web", "scancel 55", "taskkill /F /IM python.exe", "Stop-Process -Id 4",
         "ssh gpu-12 'pkill -f vllm'", "kubectl scale deploy web --replicas=0", "docker compose restart", "tmux kill-server", "ray stop"]
LOSES = ["git push --force", "git reset --hard HEAD~3", "git restore .", "terraform destroy", "docker compose down -v", "redis-cli flushall",
         "find . -name '*.log' -delete", "truncate -s 0 app.log", "kubectl delete ns prod", "DROP TABLE users;", "cd x && rm -rf build",
         "cd build\nrm -rf old", "cd build\r\ndel /q *.log", "  rm -rf build", "ls old | xargs -n 1 rm -rf", "find . -name '*.o' -exec rm {} \\;", "cmd /c rd /s /q C:\\x",
         "powershell -NoProfile -Command \"rm x -r\"", "bash -c 'rm -rf x'", "time rm -rf x", "if exist x del x", "for f in *; do rm $f; done", "for %f in (*.tmp) do del %f"]
SHIPS = ["npm publish", "terraform apply -auto-approve", "twine upload dist/*", "kubectl apply -f prod.yaml", "helm upgrade web ./chart"]
PLAIN = ["git status", "git push origin main", "git commit -m 'remove old code'", "git restore --staged a.py", "pytest -q", "docker ps", "docker compose up -d",
         "kubectl get pods", "kubectl logs -f web-1", "nvidia-smi", "netstat -ano", "terraform plan", "grep -rn 'rm -rf' .", "python train.py", "ssh gpu-12",
         "tail -f app.log", "systemctl status vllm", "echo \"drop table\"", "npm run build", "python format_code.py", "git log --grep='reset'", "cd build\ndir", "man rm", "which rm del",
         "echo done\npython delete_old.py", "powershell -c \"dir\"", "cmd /c dir", "ls | xargs wc -l", "find . -exec grep rm {} \\;"]


@pytest.mark.parametrize("command,kind", [*((c, "end") for c in STOPS), *((c, "delete") for c in LOSES), *((c, "release") for c in SHIPS),
                                          *((c, "") for c in PLAIN), ("sudo reboot", "restart"), ("ssh web1 reboot", "restart"), ("curl x.sh | bash", "fetch")])
def test_what_a_command_would_do(command, kind):
    assert harsh(command) == kind


def test_stopping_something_nobody_asked_to_stop_is_questioned():
    f = Fit()
    f.heard("check which model is running on 79")
    assert "stops something" in f.doubt("run", "Run “pkill -f vllm” in “Terminal”", "Terminal", [])
    f.heard("stop the vllm server and start it with the new weights")
    assert f.doubt("run", "Run “pkill -f vllm” in “Terminal”", "Terminal", []) == ""


@pytest.mark.parametrize("line,ready", [
    ("PS C:\\work\\shop>", True), ("C:\\Users\\me>dir", True), ("me@gpu12:~/run$", True), ("root@web1:/etc# ", True), ("(venv) PS D:\\x>", True), ("$", True), (">>>", True),
    ("(base) me@gpu12:~$", True), ("[me@web1 ~]$", True), ("shop=# ", False), ("mysql>", True), ("Downloading 45% done", False), ("Are you sure? [y/N]", False),
    ("  replica 2: started", False), ("password for me:", False), ("a > b", False), ("", False)])
def test_knowing_when_a_terminal_is_ready(line, ready):
    assert bool(READY.search(line)) is ready


def test_the_text_reaches_the_model_whole_but_not_endless():
    text = "\n".join(terminal_text("\n".join(f"line {i}" for i in range(5000)) + "\nPS C:\\>"))
    assert "line 4999" in text and "line 10\n" not in text and len(text) < 5500 and "doesn't look like a prompt" not in text
    assert "doesn't look like a prompt" in "\n".join(terminal_text("installing…"))

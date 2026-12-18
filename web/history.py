#!/usr/bin/env python3
"""What bosun (the shell) keeps of what it did, in Bosun's database (#187, store.py): the watcher's log and records, and the
log of each build that ended. bosun reaches the database through this, never the sqlite3 command. The database is
store.default_path() (BOSUN_DB); its first use reads in once what BOSUN_ROOT and the settings folder held in files before,
and says so once on standard error.

  history.py ok                           whether the database can be read and written
  history.py log <line>                   a line of the watcher's log, as written: "<ISO time> <name>: <words>"
  history.py lines [<text>]               the watcher's log, a line each, the oldest first; with text, the lines that hold it
  history.py get <name>                   a record's value
  history.py has <name>                   whether there is such a record
  history.py set <name> <value>           a record, made or changed
  history.py del <name>...                records removed
  history.py items <prefix>               the records whose name begins so, "<name>\t<value>" a line
  history.py build-in <id> <label> <start> <file>
                                          the log of a build that ended, from its file, which is removed once it is in
  history.py build-out <id> [<start>]     the log of build <id> that ended: of the builds of its id, the one that started
                                          nearest to start (epoch seconds), within a day of it; without, the newest
  history.py clear                        forget the finished jobs and the builds' logs (bosun clear)
  history.py anew                         why the database was begun anew where one was lost (exit 0), till anew-done;
                                          exit 1 where it was not: the watcher's next pass then queues none of what is
                                          assigned, and records it (#187)
  history.py anew-done                    that pass is done

It exits 0 where it did what was asked, 1 where there is no such record or log, and 2 where the database cannot be read or
written now (it is locked past store.WAIT seconds, corrupt, of a later Bosun, or out of reach), which is said on standard
error with the file's name. It never moves the file aside: the server's Store does that. Its caller decides what is safe:
the watcher queues nothing it cannot read or record (bosun's watch_issues).
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import store  # noqa: E402

USAGE = __doc__.split('\n\n')[1]


def main(argv):
    if not argv:
        print(USAGE, file=sys.stderr)
        return 2
    kept = store.Kept(root=store.default_root(), config=store.default_config())
    word, args = argv[0], argv[1:]
    out = sys.stdout
    try:
        if word == 'ok' and not args:
            kept.transaction(lambda db: db.execute("INSERT OR REPLACE INTO meta VALUES ('written', ?)", (str(int(time.time())),)))
        elif word == 'log' and len(args) == 1:
            kept.append(args[0])
        elif word == 'lines' and len(args) <= 1:
            for line in kept.lines(*args):
                out.write(line + '\n')
        elif word in ('get', 'has') and len(args) == 1:
            v = kept.get(args[0])
            if v is None:
                return 1
            if word == 'get':
                out.write(v + '\n')
        elif word == 'set' and len(args) == 2:
            kept.set(*args)
        elif word == 'del' and args:
            kept.delete(*args)
        elif word == 'items' and len(args) == 1:
            for k, v in kept.items(args[0]):
                out.write(f'{k}\t{v}\n')
        elif word == 'build-in' and len(args) == 4:
            ident, label, start, path = args
            try:
                with open(path, 'rb') as f:
                    data = f.read()
                ended = os.stat(path).st_mtime
            except OSError as e:
                print(f'history.py: {e}', file=sys.stderr)
                return 1
            kept.put_build(int(ident), float(start), label, ended, data)
            store.remove([path])
        elif word == 'anew' and not args:
            why = kept.anew()
            if why is None:
                return 1
            out.write(why + '\n')
        elif word == 'anew-done' and not args:
            kept.anew_done()
        elif word == 'build-out' and len(args) in (1, 2):
            data = kept.build(int(args[0]), near=float(args[1]) if len(args) == 2 else None)
            if data is None:
                return 1
            out.flush()
            sys.stdout.buffer.write(data)
        elif word == 'clear' and not args:
            kept.forget()
        else:
            print(USAGE, file=sys.stderr)
            return 2
    except store.Unavailable as e:
        print(f'bosun: the database cannot be used now: {e}', file=sys.stderr)
        return 2
    except ValueError:
        print(USAGE, file=sys.stderr)
        return 2
    finally:
        kept.close()
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

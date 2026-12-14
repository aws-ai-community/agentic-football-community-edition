import * as cdk from 'aws-cdk-lib';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as path from 'path';
import { execFileSync } from 'child_process';
import { Construct } from 'constructs';

/**
 * Lambda layer holding UnityPy and Pillow for the avatar extraction function.
 *
 * UnityPy's texture decoders are native code, so the wheels must match the
 * function's runtime and architecture (Python 3.12, x86_64). `pip` is told to
 * pick those wheels itself, so building the layer needs network access to
 * PyPI but not Docker. If the local build fails, CDK falls back to building
 * the same layer inside a Python build image.
 */
const PLATFORMS = ['manylinux_2_28_x86_64', 'manylinux_2_17_x86_64', 'manylinux2014_x86_64'];

function pipArgs(target: string): string[][] {
  const platform = PLATFORMS.flatMap((p) => ['--platform', p]);
  return [
    ['install', '--quiet', '--target', target, ...platform, '--implementation', 'cp',
      '--python-version', '3.12', '--only-binary=:all:', '--no-deps',
      '-r', 'requirements-binary.txt'],
    // Source-only, pure Python: built for whichever interpreter runs pip.
    ['install', '--quiet', '--target', target, '--no-deps', '-r', 'requirements-pure.txt'],
  ];
}

export function createAvatarLayer(scope: Construct, id: string, layerDir: string): lambda.LayerVersion {
  const dockerCommand = pipArgs('/asset-output/python')
    .map((a) => ['python3', '-m', 'pip', ...a].join(' '))
    .join(' && ');
  return new lambda.LayerVersion(scope, id, {
    description: 'UnityPy and Pillow (x86_64, Python 3.12) for deploy-time avatar extraction',
    compatibleRuntimes: [lambda.Runtime.PYTHON_3_12],
    compatibleArchitectures: [lambda.Architecture.X86_64],
    code: lambda.Code.fromAsset(layerDir, {
      bundling: {
        image: cdk.DockerImage.fromRegistry('public.ecr.aws/sam/build-python3.12'),
        platform: 'linux/amd64',
        command: ['bash', '-c', dockerCommand],
        local: {
          tryBundle(outputDir: string): boolean {
            const target = path.join(outputDir, 'python');
            try {
              for (const args of pipArgs(target)) {
                execFileSync('python3', ['-m', 'pip', ...args], { cwd: layerDir, stdio: 'inherit' });
              }
              return true;
            } catch (e) {
              console.warn(`Local avatar layer build failed (${(e as Error).message}); trying Docker.`);
              return false;
            }
          },
        },
      },
    }),
  });
}
